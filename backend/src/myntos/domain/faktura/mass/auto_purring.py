"""Scheduled auto-purring plans, preview, manual execution, and background sweep."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.core.doc_mail import is_eea_doc_mail_configured
from myntos.core.schedule import is_oslo_quiet_hours, seconds_until_aligned_tick
from myntos.domain.faktura import payments as payment_service
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import reminders as reminder_service
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceStatus,
    ReminderKind,
    SalesDocument,
)
from myntos.domain.faktura.payments import PaymentState, today_in_norway
from myntos.domain.faktura.portal_errors import InvalidAutoPurringPlanError
from myntos.domain.faktura.portal_models import (
    AutoPurringPlan,
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
)
from myntos.domain.ledger.models import Company, Party
from myntos.domain.ledger.posting import ZERO
from myntos.storage.base import DocumentStorage

logger = logging.getLogger(__name__)

_MIN_STATUTORY_DAYS: Final = reminder_service.MIN_DAYS_BEFORE_FEE  # 14 days
_OSLO = ZoneInfo("Europe/Oslo")
# Hourly wall-clock-aligned sweep (>= 5 min to preserve Neon scale-to-zero).
DEFAULT_AUTO_PURRING_SWEEP_INTERVAL_SECONDS: Final = 3600
_MIN_SWEEP_INTERVAL_SECONDS: Final = 300
_FIRST_SWEEP_DELAY_SECONDS: Final = 120


@dataclass(frozen=True)
class AutoPurringPlanView:
    company_id: int
    enabled: bool
    reminder_days_after_due: int
    purring_days_after_due: int
    inkassovarsel_days_after_due: int
    include_default_interest: bool
    auto_email_via_eea: bool
    updated_at: datetime | None


@dataclass(frozen=True)
class DueAutoPurringItem:
    document_id: int
    document_number: str
    buyer_name: str
    due_date: date
    days_overdue: int
    recommended_kind: ReminderKind
    sequence_no: int
    new_due_date: date
    principal_amount: Decimal
    fee_amount: Decimal
    interest_amount: Decimal
    total_amount: Decimal
    allowed: bool
    blocking_reason: str | None
    warnings: tuple[str, ...]
    recipient_email: str | None = None


@dataclass(frozen=True)
class AutoPurringPreviewResult:
    plan: AutoPurringPlanView
    as_of_date: date
    items: tuple[DueAutoPurringItem, ...]


@dataclass(frozen=True)
class CreatedAutoPurringRecord:
    document_id: int
    document_number: str
    buyer_name: str
    reminder_id: int
    kind: ReminderKind
    sequence_no: int
    fee_amount: Decimal
    interest_amount: Decimal
    total_amount: Decimal
    voucher_no: str | None
    email_sent: bool
    email_error: str | None


@dataclass(frozen=True)
class AutoPurringRunResult:
    as_of_date: date
    created: tuple[CreatedAutoPurringRecord, ...]
    skipped_document_ids: tuple[int, ...]
    skipped_missing_email_document_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class AutoPurringSweepSummary:
    """Zero-PII counts from one background auto-purring sweep across companies."""

    companies_checked: int = 0
    reminders_created: int = 0
    emails_sent: int = 0
    skipped_missing_email: int = 0
    skipped_email_disabled: int = 0
    failed: int = 0


def _plan_to_view(company_id: int, plan: AutoPurringPlan | None) -> AutoPurringPlanView:
    if plan is None:
        return AutoPurringPlanView(
            company_id=company_id,
            enabled=False,
            reminder_days_after_due=7,
            purring_days_after_due=15,
            inkassovarsel_days_after_due=30,
            include_default_interest=True,
            auto_email_via_eea=False,
            updated_at=None,
        )
    return AutoPurringPlanView(
        company_id=company_id,
        enabled=plan.enabled,
        reminder_days_after_due=plan.reminder_days_after_due,
        purring_days_after_due=plan.purring_days_after_due,
        inkassovarsel_days_after_due=plan.inkassovarsel_days_after_due,
        include_default_interest=plan.include_default_interest,
        auto_email_via_eea=plan.auto_email_via_eea,
        updated_at=as_utc(plan.updated_at),
    )


async def get_auto_purring_plan(db: AsyncSession, *, company: Company) -> AutoPurringPlanView:
    """Return the company's saved auto-purring plan or statutory defaults."""
    plan = await db.scalar(select(AutoPurringPlan).where(AutoPurringPlan.company_id == company.id))
    return _plan_to_view(company.id, plan)


async def upsert_auto_purring_plan(
    db: AsyncSession,
    *,
    company: Company,
    enabled: bool,
    reminder_days_after_due: int,
    purring_days_after_due: int,
    inkassovarsel_days_after_due: int,
    include_default_interest: bool,
    auto_email_via_eea: bool,
    updated_by_user_id: int | None = None,
) -> AutoPurringPlanView:
    """Create or update the company's auto-purring plan, enforcing Norwegian 14-day rules."""
    if not (1 <= reminder_days_after_due <= 180):
        raise InvalidAutoPurringPlanError(
            "antall dager etter forfall for betalingspåminnelse må være mellom 1 og 180"
        )
    if purring_days_after_due < _MIN_STATUTORY_DAYS or purring_days_after_due > 365:
        raise InvalidAutoPurringPlanError(
            "purring med purregebyr kan tidligst planlegges 14 dager etter forfallsdato "
            "(inkassoforskriften § 1-2)"
        )
    if inkassovarsel_days_after_due < _MIN_STATUTORY_DAYS or inkassovarsel_days_after_due > 365:
        raise InvalidAutoPurringPlanError(
            "inkassovarsel kan tidligst planlegges 14 dager etter forfallsdato (inkassoloven § 9)"
        )
    if reminder_days_after_due >= purring_days_after_due:
        raise InvalidAutoPurringPlanError("betalingspåminnelse må komme før formell purring")
    if inkassovarsel_days_after_due < purring_days_after_due + _MIN_STATUTORY_DAYS:
        raise InvalidAutoPurringPlanError(
            "inkassovarsel må planlegges minst 14 dager etter formell purring for å overholde "
            "14-dagersfristen i inkassoforskriften § 1-3"
        )

    plan = await db.scalar(select(AutoPurringPlan).where(AutoPurringPlan.company_id == company.id))
    now = utc_now()
    if plan is None:
        plan = AutoPurringPlan(
            company_id=company.id,
            enabled=enabled,
            reminder_days_after_due=reminder_days_after_due,
            purring_days_after_due=purring_days_after_due,
            inkassovarsel_days_after_due=inkassovarsel_days_after_due,
            include_default_interest=include_default_interest,
            auto_email_via_eea=auto_email_via_eea,
            updated_by_user_id=updated_by_user_id,
            updated_at=now,
        )
        db.add(plan)
    else:
        plan.enabled = enabled
        plan.reminder_days_after_due = reminder_days_after_due
        plan.purring_days_after_due = purring_days_after_due
        plan.inkassovarsel_days_after_due = inkassovarsel_days_after_due
        plan.include_default_interest = include_default_interest
        plan.auto_email_via_eea = auto_email_via_eea
        plan.updated_by_user_id = updated_by_user_id
        plan.updated_at = now

    await db.flush()
    return _plan_to_view(company.id, plan)


def _recommended_next_kind(
    *,
    plan: AutoPurringPlanView,
    days_overdue: int,
    records: list[reminder_service.ReminderRecord],
    as_of: date,
) -> ReminderKind | None:
    """Decide which reminder stage is next due under ``plan`` and Norwegian 14-day rules."""
    if days_overdue <= 0:
        return None
    sent_kinds = {rec.reminder.kind for rec in records}
    if ReminderKind.INKASSOVARSEL in sent_kinds:
        return None

    last_sent = max((rec.reminder.sent_date for rec in records), default=None)
    if last_sent is not None and last_sent >= as_of:
        return None

    # Enforce progressive escalation: never jump straight to an inkassovarsel as
    # the very first notice on an older overdue invoice with zero prior notices.
    has_prior_notice = any(not rec.voucher_reversed for rec in records)
    if has_prior_notice and days_overdue >= plan.inkassovarsel_days_after_due:
        # Respect the 14-day waiting window after a formal purring so we never
        # escalate to inkassovarsel before the customer's statutory deadline expires.
        purring_dates = [
            rec.reminder.sent_date
            for rec in records
            if rec.reminder.kind is ReminderKind.PURRING and not rec.voucher_reversed
        ]
        if purring_dates and (as_of - max(purring_dates)).days < _MIN_STATUTORY_DAYS:
            return None
        return ReminderKind.INKASSOVARSEL

    if ReminderKind.PURRING not in sent_kinds and days_overdue >= plan.purring_days_after_due:
        return ReminderKind.PURRING

    if not records and days_overdue >= plan.reminder_days_after_due:
        return ReminderKind.BETALINGSPAMINNELSE

    return None


async def preview_due_auto_purring(
    db: AsyncSession,
    *,
    company: Company,
    today: date | None = None,
) -> AutoPurringPreviewResult:
    """Preview all overdue invoices currently due for their next planned reminder stage."""
    as_of = today or today_in_norway()
    plan = await get_auto_purring_plan(db, company=company)

    overdue_docs = list(
        await db.scalars(
            select(SalesDocument)
            .options(selectinload(SalesDocument.lines), selectinload(SalesDocument.party))
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.status == InvoiceStatus.UTSTEDT,
                SalesDocument.document_type == DocumentType.FAKTURA,
                SalesDocument.due_date.is_not(None),
                SalesDocument.due_date < as_of,
            )
            .order_by(SalesDocument.due_date.asc(), SalesDocument.id.asc())
        )
    )
    if not overdue_docs:
        return AutoPurringPreviewResult(plan=plan, as_of_date=as_of, items=())

    settlement_map = await payment_service.settlements(db, company=company, documents=overdue_docs)
    reminders_by_doc = await reminder_service._load_reminders_batch(
        db, company=company, document_pks=[doc.id for doc in overdue_docs]
    )
    known_emails = await _last_sent_invoice_emails(
        db, company_id=company.id, document_ids=[doc.id for doc in overdue_docs]
    )
    items: list[DueAutoPurringItem] = []

    for doc in overdue_docs:
        settlement = settlement_map.get(doc.id)
        if settlement is None or settlement.outstanding <= ZERO:
            continue
        if settlement.state not in {PaymentState.UBETALT, PaymentState.DELVIS_BETALT}:
            continue
        assert doc.due_date is not None  # noqa: S101 - filtered in SQL
        days_overdue = (as_of - doc.due_date).days
        records = reminders_by_doc.get(doc.id, [])
        recommended = _recommended_next_kind(
            plan=plan, days_overdue=days_overdue, records=records, as_of=as_of
        )
        if recommended is None:
            continue

        include_interest = plan.include_default_interest and recommended in {
            ReminderKind.PURRING,
            ReminderKind.INKASSOVARSEL,
        }
        preview = reminder_service._evaluate_reminder(
            document=doc,
            settlement=settlement,
            records=records,
            kind=recommended,
            sent_date=as_of,
            new_due_date=None,
            fee_amount=None,
            include_interest=include_interest,
            interest_rate_override=None,
            today=as_of,
            strict=False,
        )
        items.append(
            DueAutoPurringItem(
                document_id=doc.id,
                document_number=doc.document_number or str(doc.id),
                buyer_name=doc.buyer_name,
                due_date=doc.due_date,
                days_overdue=days_overdue,
                recommended_kind=recommended,
                sequence_no=preview.sequence_no,
                new_due_date=preview.new_due_date,
                principal_amount=preview.principal_amount,
                fee_amount=preview.fee_amount,
                interest_amount=preview.interest_amount,
                total_amount=preview.total_amount,
                allowed=preview.allowed,
                blocking_reason=preview.blocking_reason,
                warnings=preview.warnings,
                recipient_email=known_emails.get(doc.id),
            )
        )

    return AutoPurringPreviewResult(plan=plan, as_of_date=as_of, items=tuple(items))


async def _last_sent_invoice_emails(
    db: AsyncSession,
    *,
    company_id: int,
    document_ids: Sequence[int],
) -> dict[int, str]:
    """Resolve recipient email per invoice: last sent invoice email, else saved ``Party.email``.

    Invoices delivered via EHF, paper, or share link have no prior email log row,
    so falling back to the customer's registered ``Party.email`` allows scheduled
    reminders to reach them automatically without re-entering the address.
    """
    ids = list(dict.fromkeys(document_ids))
    if not ids:
        return {}
    rows = (
        await db.execute(
            select(DocumentEmailLog.document_ref_id, DocumentEmailLog.recipient_email)
            .where(
                DocumentEmailLog.company_id == company_id,
                DocumentEmailLog.document_kind == DocumentEmailKind.FAKTURA,
                DocumentEmailLog.document_ref_id.in_(ids),
                DocumentEmailLog.status == DocumentEmailStatus.SENDT,
            )
            .order_by(DocumentEmailLog.sent_at.desc(), DocumentEmailLog.id.desc())
        )
    ).all()
    resolved: dict[int, str] = {}
    for doc_id, email in rows:
        if doc_id not in resolved and email and email.strip():
            resolved[int(doc_id)] = email.strip()

    missing_ids = [doc_id for doc_id in ids if doc_id not in resolved]
    if missing_ids:
        party_rows = (
            await db.execute(
                select(SalesDocument.id, Party.email)
                .join(
                    Party,
                    (Party.id == SalesDocument.party_id) & (Party.company_id == company_id),
                )
                .where(
                    SalesDocument.company_id == company_id,
                    SalesDocument.id.in_(missing_ids),
                    Party.email.is_not(None),
                )
            )
        ).all()
        for doc_id, party_email in party_rows:
            if doc_id not in resolved and party_email and party_email.strip():
                resolved[int(doc_id)] = party_email.strip()

    return resolved


async def _notify_missing_email_invoices(
    db: AsyncSession,
    *,
    company: Company,
    missing_count: int,
    as_of: date,
) -> None:
    """Best-effort push notification alerting company users to overdue invoices lacking email."""
    if missing_count <= 0:
        return
    try:
        from myntos.core.i18n import normalize_language
        from myntos.domain.notifications.models import NotificationCategory
        from myntos.domain.notifications.service.dispatch import (
            _eligible_company_recipients,
            dispatch_to_recipient,
        )
        from myntos.domain.notifications.transport import PushPayload, brand_display_name

        recipients = await _eligible_company_recipients(
            db,
            company.id,
            category=NotificationCategory.UNPAID_INVOICES,
        )
        if not recipients:
            return
        brand = brand_display_name()
        for rec in recipients:
            lang = normalize_language(rec.user.preferred_language)
            if lang == "en":
                title = "Overdue invoices need an email address"
                body = (
                    f"{missing_count} overdue invoice(s) could not be reminded automatically "
                    f"because no customer email address is recorded. Open {brand} to send manually."
                )
            else:
                unit = "forfalt faktura" if missing_count == 1 else "forfalte fakturaer"
                title = "Purring mangler e-postadresse"
                body = (
                    f"{missing_count} {unit} ble hoppet over i automatisk purreløp fordi "
                    f"kunden mangler registrert e-postadresse. Åpne {brand} for å purre manuelt."
                )
            payload = PushPayload(
                title=title,
                body=body,
                category=NotificationCategory.UNPAID_INVOICES.value,
                event_type="auto_purring_missing_email",
                channel_id="invoices",
                time_sensitive=False,
                data={
                    "type": "auto_purring_missing_email",
                    "company_id": company.id,
                    "route": "/utsendelse/",
                    "missing_count": missing_count,
                },
            )
            dedupe_key = (
                f"user:{rec.user.id}:auto_purring_no_email:{company.id}:{as_of.isoformat()}"
            )
            await dispatch_to_recipient(
                db,
                user_id=rec.user.id,
                company_id=company.id,
                devices=rec.devices,
                payload=payload,
                category=NotificationCategory.UNPAID_INVOICES,
                dedupe_key=dedupe_key,
            )
    except Exception:
        logger.warning(
            "Could not dispatch missing-email auto-purring notification for company_id=%s",
            company.id,
        )


async def run_due_auto_purring(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_ids: Sequence[int] | None = None,
    recipient_emails: Mapping[int, str] | None = None,
    send_emails: bool = False,
    created_by_user_id: int | None = None,
    today: date | None = None,
    manual: bool = True,
) -> AutoPurringRunResult:
    """Issue due reminders according to the company's auto-purring plan.

    Delegates every creation to :func:`myntos.domain.faktura.reminders.create_reminder`,
    archiving each PDF and posting balanced 1500/3900/8050 vouchers whenever
    purregebyr or forsinkelsesrente is non-zero.

    When ``manual=False`` (unattended background sweep), reminders are strictly
    email-delivery-gated: if ``plan.auto_email_via_eea`` is off, EEA document
    email is unconfigured, the invoice has no resolved recipient email, or the
    outbound email fails, **no** :class:`InvoiceReminder` is persisted and **no**
    fee/interest voucher is booked on 1500/3900/8050.
    """
    from myntos.domain.faktura.errors import InvalidReminderError

    as_of = today or today_in_norway()
    preview_result = await preview_due_auto_purring(db, company=company, today=as_of)
    selected_ids = set(document_ids) if document_ids is not None else None
    email_map: dict[int, str] = {}
    for item in preview_result.items:
        if item.recipient_email:
            email_map[item.document_id] = item.recipient_email
    if recipient_emails is not None:
        for doc_id, addr in recipient_emails.items():
            if addr and addr.strip():
                email_map[int(doc_id)] = addr.strip()
            else:
                email_map.pop(int(doc_id), None)

    created: list[CreatedAutoPurringRecord] = []
    skipped: list[int] = []
    skipped_missing_email: list[int] = []

    if not manual:
        # Automated sweep: never charge customers for reminders nobody delivered.
        if not preview_result.plan.auto_email_via_eea or not is_eea_doc_mail_configured():
            for item in preview_result.items:
                if selected_ids is not None and item.document_id not in selected_ids:
                    continue
                skipped.append(item.document_id)
            return AutoPurringRunResult(
                as_of_date=as_of,
                created=(),
                skipped_document_ids=tuple(skipped),
                skipped_missing_email_document_ids=(),
            )

        for item in preview_result.items:
            if selected_ids is not None and item.document_id not in selected_ids:
                continue
            if not item.allowed:
                skipped.append(item.document_id)
                continue
            target_email = (email_map.get(item.document_id) or "").strip()
            if not target_email:
                skipped.append(item.document_id)
                skipped_missing_email.append(item.document_id)
                continue

            include_interest = (
                preview_result.plan.include_default_interest
                and item.recommended_kind in {ReminderKind.PURRING, ReminderKind.INKASSOVARSEL}
            )
            pdf_key_to_cleanup: str | None = None
            delivered = False
            try:
                async with db.begin_nested() as sp:
                    record = await reminder_service.create_reminder(
                        db,
                        storage,
                        company=company,
                        document_pk=item.document_id,
                        kind=item.recommended_kind,
                        sent_date=as_of,
                        include_interest=include_interest,
                        created_by_user_id=created_by_user_id,
                        today=as_of,
                    )
                    pdf_key_to_cleanup = record.reminder.pdf_storage_key
                    log, _ = await portal_service.send_company_document_email(
                        db,
                        storage,
                        company=company,
                        document_kind=DocumentEmailKind.PURRING,
                        document_ref_id=record.reminder.id,
                        recipient_email=target_email,
                        include_share_link=True,
                        include_pdf=True,
                        sent_by_user_id=created_by_user_id,
                    )
                    if log.status is not DocumentEmailStatus.SENDT:
                        await sp.rollback()
                    else:
                        delivered = True
                        created.append(
                            CreatedAutoPurringRecord(
                                document_id=item.document_id,
                                document_number=item.document_number,
                                buyer_name=item.buyer_name,
                                reminder_id=record.reminder.id,
                                kind=record.reminder.kind,
                                sequence_no=record.reminder.sequence_no,
                                fee_amount=record.reminder.fee_amount,
                                interest_amount=record.reminder.interest_amount,
                                total_amount=record.reminder.total_amount,
                                voucher_no=record.voucher_no,
                                email_sent=True,
                                email_error=None,
                            )
                        )
            except InvalidReminderError:
                skipped.append(item.document_id)
                continue
            except Exception:
                logger.warning(
                    "Automated purring email delivery raised for company_id=%s document_id=%s",
                    company.id,
                    item.document_id,
                )
                delivered = False

            if delivered:
                # Commit each delivered reminder immediately so a failure on a
                # later invoice can never roll back an email already sent.
                await db.commit()
            else:
                skipped.append(item.document_id)
                if pdf_key_to_cleanup:
                    with contextlib.suppress(Exception):
                        await storage.delete(pdf_key_to_cleanup)

        return AutoPurringRunResult(
            as_of_date=as_of,
            created=tuple(created),
            skipped_document_ids=tuple(skipped),
            skipped_missing_email_document_ids=tuple(skipped_missing_email),
        )

    pending_emails: list[tuple[int, int, str]] = []
    should_email = send_emails or preview_result.plan.auto_email_via_eea

    # Phase 1 (interactive manual run): create and persist each selected reminder
    # inside a savepoint so a validation failure on a later invoice can never
    # roll back reminders already created.
    for item in preview_result.items:
        if selected_ids is not None and item.document_id not in selected_ids:
            continue
        if not item.allowed:
            skipped.append(item.document_id)
            continue

        include_interest = (
            preview_result.plan.include_default_interest
            and item.recommended_kind in {ReminderKind.PURRING, ReminderKind.INKASSOVARSEL}
        )

        try:
            async with db.begin_nested():
                record = await reminder_service.create_reminder(
                    db,
                    storage,
                    company=company,
                    document_pk=item.document_id,
                    kind=item.recommended_kind,
                    sent_date=as_of,
                    include_interest=include_interest,
                    created_by_user_id=created_by_user_id,
                    today=as_of,
                )
        except InvalidReminderError:
            skipped.append(item.document_id)
            continue

        idx = len(created)
        target_email = (email_map.get(item.document_id) or "").strip()
        email_error: str | None = None
        if should_email:
            if not target_email:
                skipped_missing_email.append(item.document_id)
                email_error = "Kunden mangler registrert e-postadresse"
            elif not is_eea_doc_mail_configured():
                email_error = "E-postutsending av dokumenter er midlertidig utilgjengelig"
            else:
                pending_emails.append((idx, record.reminder.id, target_email))

        created.append(
            CreatedAutoPurringRecord(
                document_id=item.document_id,
                document_number=item.document_number,
                buyer_name=item.buyer_name,
                reminder_id=record.reminder.id,
                kind=record.reminder.kind,
                sequence_no=record.reminder.sequence_no,
                fee_amount=record.reminder.fee_amount,
                interest_amount=record.reminder.interest_amount,
                total_amount=record.reminder.total_amount,
                voucher_no=record.voucher_no,
                email_sent=False,
                email_error=email_error,
            )
        )

    # Phase 2: flush/commit persisted reminders before dispatching external emails.
    if pending_emails:
        await db.commit()
        for idx, reminder_id, target_email in pending_emails:
            log, _ = await portal_service.send_company_document_email(
                db,
                storage,
                company=company,
                document_kind=DocumentEmailKind.PURRING,
                document_ref_id=reminder_id,
                recipient_email=target_email,
                include_share_link=True,
                include_pdf=True,
                sent_by_user_id=created_by_user_id,
            )
            prev = created[idx]
            created[idx] = CreatedAutoPurringRecord(
                document_id=prev.document_id,
                document_number=prev.document_number,
                buyer_name=prev.buyer_name,
                reminder_id=prev.reminder_id,
                kind=prev.kind,
                sequence_no=prev.sequence_no,
                fee_amount=prev.fee_amount,
                interest_amount=prev.interest_amount,
                total_amount=prev.total_amount,
                voucher_no=prev.voucher_no,
                email_sent=log.status.value == "sendt",
                email_error=log.error_message,
            )

    return AutoPurringRunResult(
        as_of_date=as_of,
        created=tuple(created),
        skipped_document_ids=tuple(skipped),
        skipped_missing_email_document_ids=tuple(skipped_missing_email),
    )


def _auto_purring_sweep_interval_seconds() -> int:
    """Resolve the background auto-purring sweep interval in seconds (0 disables)."""
    configured = getattr(get_settings(), "auto_purring_sweep_interval_seconds", None)
    if configured is not None:
        return int(configured)
    raw = os.environ.get("AUTO_PURRING_SWEEP_INTERVAL_SECONDS")
    if raw is not None and raw.strip():
        try:
            return int(raw.strip())
        except ValueError:
            logger.warning("Ignoring invalid AUTO_PURRING_SWEEP_INTERVAL_SECONDS value")
    return DEFAULT_AUTO_PURRING_SWEEP_INTERVAL_SECONDS


async def sweep_due_auto_purring(
    sessions: async_sessionmaker[AsyncSession],
    storage_factory: Callable[[], DocumentStorage],
    *,
    today: date | None = None,
) -> AutoPurringSweepSummary:
    """Run scheduled auto-purring for every active company with an enabled plan.

    Each company executes inside its own isolated database session so a locked
    period or missing configuration in one company never interrupts others.
    Test/sandbox companies and closed companies are skipped, and storage is
    constructed lazily only when at least one reminder is actually due.
    """
    as_of = today or today_in_norway()
    async with sessions() as db:
        enabled_company_ids = list(
            await db.scalars(
                select(AutoPurringPlan.company_id)
                .join(Company, Company.id == AutoPurringPlan.company_id)
                .where(
                    AutoPurringPlan.enabled.is_(True),
                    Company.closed_at.is_(None),
                    Company.is_test.is_(False),
                )
                .order_by(AutoPurringPlan.company_id.asc())
            )
        )

    if not enabled_company_ids:
        return AutoPurringSweepSummary()

    storage: DocumentStorage | None = None
    companies_checked = 0
    reminders_created = 0
    emails_sent = 0
    skipped_missing_email = 0
    skipped_email_disabled = 0
    failed = 0

    for company_id in enabled_company_ids:
        companies_checked += 1
        try:
            async with sessions() as db:
                company = await db.scalar(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(
                        Company.id == company_id,
                        Company.closed_at.is_(None),
                        Company.is_test.is_(False),
                    )
                )
                if company is None:
                    continue
                plan = await db.scalar(
                    select(AutoPurringPlan).where(
                        AutoPurringPlan.company_id == company.id,
                        AutoPurringPlan.enabled.is_(True),
                    )
                )
                if plan is None:
                    continue

                if not plan.auto_email_via_eea or not is_eea_doc_mail_configured():
                    # Never create reminders or book fees/interest in an unattended
                    # background sweep when outbound EEA email is off or unconfigured.
                    skipped_email_disabled += 1
                    continue

                preview_result = await preview_due_auto_purring(db, company=company, today=as_of)
                allowed_ids = [item.document_id for item in preview_result.items if item.allowed]
                if not allowed_ids:
                    continue

                if storage is None:
                    storage = storage_factory()

                recipient_emails = await _last_sent_invoice_emails(
                    db, company_id=company.id, document_ids=allowed_ids
                )

                run_result = await run_due_auto_purring(
                    db,
                    storage,
                    company=company,
                    document_ids=allowed_ids,
                    recipient_emails=recipient_emails,
                    send_emails=True,
                    created_by_user_id=plan.updated_by_user_id,
                    today=as_of,
                    manual=False,
                )
                if run_result.skipped_missing_email_document_ids:
                    skipped_missing_email += len(run_result.skipped_missing_email_document_ids)
                    await _notify_missing_email_invoices(
                        db,
                        company=company,
                        missing_count=len(run_result.skipped_missing_email_document_ids),
                        as_of=as_of,
                    )
                await db.commit()
                reminders_created += len(run_result.created)
                emails_sent += sum(1 for item in run_result.created if item.email_sent)
        except Exception:
            failed += 1
            logger.exception("Scheduled auto-purring sweep failed for company_id=%s", company_id)

    return AutoPurringSweepSummary(
        companies_checked=companies_checked,
        reminders_created=reminders_created,
        emails_sent=emails_sent,
        skipped_missing_email=skipped_missing_email,
        skipped_email_disabled=skipped_email_disabled,
        failed=failed,
    )


async def sweep_regularly(
    sessions: Callable[[], async_sessionmaker[AsyncSession]],
    storage_factory: Callable[[], DocumentStorage],
) -> None:
    """Background loop issuing scheduled auto-purring reminders during daytime Oslo hours.

    Uses UTC wall-clock alignment (``seconds_until_aligned_tick``, minimum 5
    minutes) and skips Norwegian overnight quiet hours (20:00-07:59 Oslo) so
    serverless Postgres can scale to zero between sweeps and customers never
    receive payment reminders in the middle of the night.
    """
    initial_interval = _auto_purring_sweep_interval_seconds()
    if initial_interval <= 0:
        return
    logger.info(
        "Auto-purring background sweeper enabled: interval_s=%d",
        max(_MIN_SWEEP_INTERVAL_SECONDS, int(initial_interval)),
    )
    await asyncio.sleep(_FIRST_SWEEP_DELAY_SECONDS)
    while True:
        interval = _auto_purring_sweep_interval_seconds()
        if interval <= 0:
            return
        try:
            now_oslo = utc_now().astimezone(_OSLO)
            if not is_oslo_quiet_hours(now_oslo, start_hour=20, end_hour=8):
                sweep_started = time.monotonic()
                summary = await sweep_due_auto_purring(
                    sessions(),
                    storage_factory,
                    today=now_oslo.date(),
                )
                sweep_ms = round((time.monotonic() - sweep_started) * 1000)
                if summary.failed:
                    logger.warning(
                        "Auto-purring sweep finished with failures: "
                        "companies=%d created=%d emailed=%d failed=%d duration_ms=%d",
                        summary.companies_checked,
                        summary.reminders_created,
                        summary.emails_sent,
                        summary.failed,
                        sweep_ms,
                    )
                elif summary.reminders_created:
                    logger.info(
                        "Auto-purring sweep finished: "
                        "companies=%d created=%d emailed=%d duration_ms=%d",
                        summary.companies_checked,
                        summary.reminders_created,
                        summary.emails_sent,
                        sweep_ms,
                    )
        except Exception:
            logger.exception("Auto-purring background sweep failed")
        await asyncio.sleep(
            seconds_until_aligned_tick(max(_MIN_SWEEP_INTERVAL_SECONDS, int(interval)))
        )
