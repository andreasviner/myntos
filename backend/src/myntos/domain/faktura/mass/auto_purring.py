"""Scheduled auto-purring plans, preview, manual execution, and background sweep."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Final

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc
from myntos.core.clock import utc_now as utc_now
from myntos.core.doc_mail import (
    is_eea_doc_mail_configured as is_eea_doc_mail_configured,
)
from myntos.core.i18n import is_english
from myntos.core.mail_guard import is_recipient_suppressed
from myntos.db.session import release_db_before_io, run_uninterruptible
from myntos.domain.bilag import service as bilag_service
from myntos.domain.faktura import payments as payment_service
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import portal_delivery
from myntos.domain.faktura import reminders as reminder_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.mass._auto_purring_sweeper import (
    DEFAULT_AUTO_PURRING_SWEEP_INTERVAL_SECONDS as DEFAULT_AUTO_PURRING_SWEEP_INTERVAL_SECONDS,
)
from myntos.domain.faktura.mass._auto_purring_sweeper import (
    AutoPurringSweepSummary as AutoPurringSweepSummary,
)
from myntos.domain.faktura.mass._auto_purring_sweeper import (
    _auto_purring_sweep_interval_seconds as _auto_purring_sweep_interval_seconds,
)
from myntos.domain.faktura.mass._auto_purring_sweeper import (
    _run_manual_auto_purring as _run_manual_auto_purring,
)
from myntos.domain.faktura.mass._auto_purring_sweeper import (
    _try_company_sweep_lock as _try_company_sweep_lock,
)
from myntos.domain.faktura.mass._auto_purring_sweeper import (
    preupload_manual_purring_pdfs as preupload_manual_purring_pdfs,
)
from myntos.domain.faktura.mass._auto_purring_sweeper import (
    sweep_due_auto_purring as sweep_due_auto_purring,
)
from myntos.domain.faktura.mass._auto_purring_sweeper import (
    sweep_regularly as sweep_regularly,
)
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceReminder,
    InvoiceStatus,
    ReminderKind,
    SalesDocument,
)
from myntos.domain.faktura.payments import PaymentState
from myntos.domain.faktura.payments import today_in_norway as today_in_norway
from myntos.domain.faktura.portal_errors import InvalidAutoPurringPlanError
from myntos.domain.faktura.portal_models import (
    AutoPurringPlan,
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
)
from myntos.domain.ledger import period_locks
from myntos.domain.ledger.chart import (
    INTEREST_INCOME_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    REMINDER_FEE_ACCOUNT,
)
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Account, Company, Party
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.storage.base import DocumentStorage

logger = logging.getLogger(__name__)

_ORPHANED_STAGED_PURRING_REASON: Final = (
    "en automatisk purring ble sendt på e-post, men purringsposten ble ikke lagret; "
    "opprett purringen manuelt for å fullføre og koble e-postloggen"
)
_ORPHANED_STAGED_PURRING_REASON_EN: Final = (
    "An automatic reminder was emailed, but the reminder record was not saved; "
    "create the reminder manually to complete and link the email log."
)
_MIN_STATUTORY_DAYS: Final = reminder_service.MIN_DAYS_BEFORE_FEE  # 14 days


def _build_email_map(
    items: Sequence[DueAutoPurringItem],
    recipient_emails: Mapping[int, str] | None,
) -> dict[int, str]:
    email_map: dict[int, str] = {}
    for item in items:
        if item.recipient_email:
            email_map[item.document_id] = item.recipient_email
    if recipient_emails is not None:
        for doc_id, addr in recipient_emails.items():
            if addr and addr.strip():
                email_map[int(doc_id)] = addr.strip()
            else:
                email_map.pop(int(doc_id), None)
    return email_map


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
    if auto_email_via_eea:
        require_non_test_company(company, feature="Utsending av dokument på e-post")

    # Canonical lock order: Company (FOR NO KEY UPDATE) -> AutoPurringPlan so
    # concurrent first upserts serialize cleanly without deadlocking against
    # PostgreSQL FOR KEY SHARE locks acquired by child-table INSERTs.
    locked_company_id = await db.scalar(
        select(Company.id)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update(key_share=True)
    )
    if locked_company_id is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    plan = await db.scalar(
        select(AutoPurringPlan)
        .where(AutoPurringPlan.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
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
    active_records = [rec for rec in records if not rec.voucher_reversed]
    active_kinds = {rec.reminder.kind for rec in active_records}
    if ReminderKind.INKASSOVARSEL in active_kinds:
        return None

    last_sent = max((rec.reminder.sent_date for rec in records), default=None)
    if last_sent is not None and last_sent >= as_of:
        return None

    # Never escalate before an active notice's promised payment deadline has
    # arrived (inkassoloven § 8 / god inkassoskikk).
    latest_active_due = max((rec.reminder.new_due_date for rec in active_records), default=None)
    if latest_active_due is not None and as_of < latest_active_due:
        return None

    # Enforce progressive escalation: never jump straight to an inkassovarsel as
    # the very first notice on an older overdue invoice with zero prior notices.
    has_prior_notice = bool(active_records)
    if has_prior_notice and days_overdue >= plan.inkassovarsel_days_after_due:
        # Respect the 14-day waiting window after a formal purring so we never
        # escalate to inkassovarsel before the customer's statutory deadline expires.
        purring_dates = [
            rec.reminder.sent_date
            for rec in active_records
            if rec.reminder.kind is ReminderKind.PURRING
        ]
        if purring_dates and (as_of - max(purring_dates)).days < _MIN_STATUTORY_DAYS:
            return None
        return ReminderKind.INKASSOVARSEL

    if ReminderKind.PURRING not in active_kinds and days_overdue >= plan.purring_days_after_due:
        return ReminderKind.PURRING

    if not active_records and days_overdue >= plan.reminder_days_after_due:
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
    orphaned_staged_refs: set[tuple[int, int | None]] = set()
    for ref_id in await db.scalars(
        select(DocumentEmailLog.document_ref_id).where(
            DocumentEmailLog.company_id == company.id,
            DocumentEmailLog.document_kind == DocumentEmailKind.PURRING,
            DocumentEmailLog.document_ref_id < 0,
            DocumentEmailLog.status == DocumentEmailStatus.SENDT,
        )
    ):
        decoded_doc_id, decoded_seq = portal_delivery.decode_staged_purring_ref_id(int(ref_id))
        if decoded_doc_id is not None:
            orphaned_staged_refs.add((decoded_doc_id, decoded_seq))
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
        has_orphaned_staged = (doc.id, preview.sequence_no) in orphaned_staged_refs or (
            doc.id,
            None,
        ) in orphaned_staged_refs
        allowed = preview.allowed and not has_orphaned_staged
        orphaned_reason = (
            _ORPHANED_STAGED_PURRING_REASON_EN if is_english() else _ORPHANED_STAGED_PURRING_REASON
        )
        blocking_reason = orphaned_reason if has_orphaned_staged else preview.blocking_reason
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
                allowed=allowed,
                blocking_reason=blocking_reason,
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


async def _can_book_reminder_voucher(
    db: AsyncSession,
    *,
    company: Company,
    sent_date: date,
    fee_amount: Decimal,
    interest_amount: Decimal,
) -> bool:
    """Read-only, lock-free preflight checking whether a fee/interest voucher can be booked.

    Called in automated sweeps strictly BEFORE emailing a customer a statutory
    fee/interest demand so a closed financial year, locked accounting period,
    wound-up company, or deactivated GL account never leaves a customer holding
    an emailed fee notice with no matching ledger voucher or reminder record.
    """
    if await period_locks.check_date_postable_readonly(db, company, sent_date) is not None:
        return False
    needed = {RECEIVABLES_ACCOUNT}
    if fee_amount > ZERO:
        needed.add(REMINDER_FEE_ACCOUNT)
    if interest_amount > ZERO:
        needed.add(INTEREST_INCOME_ACCOUNT)
    accounts = {
        acc.account_number: acc
        for acc in await db.scalars(
            select(Account).where(
                Account.company_id == company.id,
                Account.account_number.in_(needed),
            )
        )
    }
    receivables = accounts.get(RECEIVABLES_ACCOUNT)
    if receivables is None or not receivables.is_active:
        return False
    for opt_number in needed - {RECEIVABLES_ACCOUNT}:
        acct = accounts.get(opt_number)
        if acct is not None and not acct.is_active:
            return False
    return True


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
    email_rate_limit_check: Callable[[], None] | None = None,
    respect_plan_auto_email: bool = True,
) -> AutoPurringRunResult:
    """Issue due reminders according to the company's auto-purring plan.

    Unattended sweeps (``manual=False``) are email-delivery-gated: no reminder or
    fee voucher is booked unless the staged email succeeds. Both manual and
    automated runs serialize under ``_try_company_sweep_lock``.
    """
    from myntos.domain.faktura.errors import InvalidReminderError, ReminderNotAllowedError

    as_of = today or today_in_norway()
    if manual:
        # Acquire the same company sweep lock as automated sweeps so a manual run
        # can never race with an in-flight background SMTP send and double-email.
        async with _try_company_sweep_lock(db, company.id) as acquired:
            if not acquired:
                raise ReminderNotAllowedError(
                    "en automatisk purringskjøring pågår allerede for dette selskapet; "
                    "prøv igjen om et øyeblikk"
                )
            return await _run_manual_auto_purring(
                db,
                storage,
                company=company,
                as_of=as_of,
                document_ids=document_ids,
                recipient_emails=recipient_emails,
                send_emails=send_emails,
                created_by_user_id=created_by_user_id,
                email_rate_limit_check=email_rate_limit_check,
                respect_plan_auto_email=respect_plan_auto_email,
            )

    preview_result = await preview_due_auto_purring(db, company=company, today=as_of)
    selected_ids = set(document_ids) if document_ids is not None else None
    email_map = _build_email_map(preview_result.items, recipient_emails)

    created: list[CreatedAutoPurringRecord] = []
    skipped: list[int] = []
    skipped_missing_email: list[int] = []

    if not manual:
        # Automated sweep: never charge customers for reminders nobody delivered.
        if (
            not preview_result.plan.enabled
            or not preview_result.plan.auto_email_via_eea
            or not is_eea_doc_mail_configured()
        ):
            for item in preview_result.items:
                if selected_ids is None or item.document_id in selected_ids:
                    skipped.append(item.document_id)
            return AutoPurringRunResult(
                as_of_date=as_of, created=(), skipped_document_ids=tuple(skipped)
            )

        await release_db_before_io(db)
        async with _try_company_sweep_lock(db, company.id) as acquired:
            if not acquired:
                logger.info(
                    "Skipping concurrent auto-purring sweep already running for company_id=%s",
                    company.id,
                )
                for item in preview_result.items:
                    if selected_ids is None or item.document_id in selected_ids:
                        skipped.append(item.document_id)
                return AutoPurringRunResult(
                    as_of_date=as_of, created=(), skipped_document_ids=tuple(skipped)
                )

            preview_result = await preview_due_auto_purring(db, company=company, today=as_of)
            await release_db_before_io(db)
            if (
                not preview_result.plan.enabled
                or not preview_result.plan.auto_email_via_eea
                or not is_eea_doc_mail_configured()
            ):
                for item in preview_result.items:
                    if selected_ids is None or item.document_id in selected_ids:
                        skipped.append(item.document_id)
                return AutoPurringRunResult(
                    as_of_date=as_of, created=(), skipped_document_ids=tuple(skipped)
                )
            email_map = _build_email_map(preview_result.items, recipient_emails)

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
                if is_recipient_suppressed(target_email):
                    skipped.append(item.document_id)
                    continue

                # Never re-email if an earlier sweep delivered a staged purring email
                # for this exact (sales_document_id, sequence_no) whose post-send
                # reminder persistence failed (or legacy unsequenced -doc.id sentinel).
                lookup_refs = portal_delivery.staged_purring_lookup_ref_ids(
                    item.document_id, item.sequence_no
                )
                orphaned_sendt = await db.scalar(
                    select(DocumentEmailLog.id)
                    .where(
                        DocumentEmailLog.company_id == company.id,
                        DocumentEmailLog.document_kind == DocumentEmailKind.PURRING,
                        DocumentEmailLog.document_ref_id.in_(lookup_refs),
                        DocumentEmailLog.status == DocumentEmailStatus.SENDT,
                    )
                    .limit(1)
                )
                if orphaned_sendt is not None:
                    skipped.append(item.document_id)
                    continue

                include_interest = (
                    preview_result.plan.include_default_interest
                    and item.recommended_kind in {ReminderKind.PURRING, ReminderKind.INKASSOVARSEL}
                )
                # Stage & send the purring email *before* booking any InvoiceReminder,
                # SALG fee voucher, or R2 PDF blob. Zero DB locks are held across network
                # I/O, and failed/bounced deliveries leave zero GL/R2/share-link pollution.
                try:
                    document = await faktura_service.get_document(
                        db, company=company, document_pk=item.document_id
                    )
                    preview = await reminder_service.preview_reminder(
                        db,
                        company=company,
                        document_pk=item.document_id,
                        kind=item.recommended_kind,
                        sent_date=as_of,
                        include_interest=include_interest,
                        today=as_of,
                    )
                except (InvalidReminderError, ReminderNotAllowedError):
                    skipped.append(item.document_id)
                    continue
                if not preview.allowed or (
                    preview.will_post_voucher and document.currency_code != "NOK"
                ):
                    skipped.append(item.document_id)
                    continue
                if preview.will_post_voucher and not await _can_book_reminder_voucher(
                    db,
                    company=company,
                    sent_date=as_of,
                    fee_amount=preview.fee_amount,
                    interest_amount=preview.interest_amount,
                ):
                    logger.warning(
                        "Skipping automated purring before email send because GL voucher cannot "
                        "be booked (closed year, locked period, or inactive account): "
                        "company_id=%s document_id=%s",
                        company.id,
                        item.document_id,
                    )
                    skipped.append(item.document_id)
                    continue
                await release_db_before_io(db)

                sent_ok = False
                email_log_id: int | None = None
                try:
                    email_log, _ = await portal_delivery.send_staged_purring_email(
                        db,
                        storage,
                        company=company,
                        document=document,
                        preview=preview,
                        recipient_email=target_email,
                        include_share_link=True,
                        include_pdf=True,
                        sent_by_user_id=created_by_user_id,
                        portal_url_for_token=portal_service.portal_url_for_token,
                    )
                    sent_ok = email_log.status is DocumentEmailStatus.SENDT
                    email_log_id = email_log.id
                except Exception:
                    logger.warning(
                        "Automated purring email delivery raised for company_id=%s document_id=%s",
                        company.id,
                        item.document_id,
                    )
                    with contextlib.suppress(Exception):
                        await db.rollback()
                        await db.refresh(company)
                    skipped.append(item.document_id)
                    continue

                if not sent_ok:
                    # Persist DocumentEmailLog(feilet); zero vouchers/R2/share-links created.
                    with contextlib.suppress(Exception):
                        await run_uninterruptible(db.commit())
                    skipped.append(item.document_id)
                    continue

                # Commit the delivered DocumentShareLink and DocumentEmailLog(SENDT)
                # IMMEDIATELY and uninterruptibly so cancellation or a post-send error
                # during create_reminder can never roll back the customer's live 30-day
                # portal link or SENDT audit row.
                await run_uninterruptible(db.commit())

                # Provider accepted delivery: now book the reminder + fee voucher in a
                # fresh transaction and point the SENDT log at record.reminder.id.
                reminder_uploaded_keys: list[str] = []
                reminder_committed = False
                try:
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
                        expected_sequence_no=preview.sequence_no,
                        expected_fee_amount=preview.fee_amount,
                        uploaded_keys=reminder_uploaded_keys,
                    )
                    if email_log_id is not None:
                        await db.execute(
                            update(DocumentEmailLog)
                            .where(
                                DocumentEmailLog.id == email_log_id,
                                DocumentEmailLog.company_id == company.id,
                            )
                            .values(document_ref_id=record.reminder.id)
                        )

                    async def _commit_reminder() -> None:
                        nonlocal reminder_committed
                        await db.commit()
                        reminder_committed = True

                    await run_uninterruptible(_commit_reminder())
                except (InvalidReminderError, ReminderNotAllowedError):
                    logger.warning(
                        "Invoice state changed mid-flight after purring email delivery "
                        "for company_id=%s document_id=%s",
                        company.id,
                        item.document_id,
                    )
                    if reminder_uploaded_keys and not reminder_committed:
                        await bilag_service.cleanup_orphan_blobs(
                            db, storage, reminder_uploaded_keys
                        )
                    else:
                        with contextlib.suppress(Exception):
                            await db.rollback()
                    with contextlib.suppress(Exception):
                        await db.refresh(company)
                    # If the same stage was already created concurrently, link the
                    # delivered log onto that reminder so later stages stay unblocked.
                    if email_log_id is not None:
                        with contextlib.suppress(Exception):
                            existing_rem_id = await db.scalar(
                                select(InvoiceReminder.id).where(
                                    InvoiceReminder.company_id == company.id,
                                    InvoiceReminder.sales_document_id == item.document_id,
                                    InvoiceReminder.sequence_no == preview.sequence_no,
                                )
                            )
                            if existing_rem_id is not None:
                                await db.execute(
                                    update(DocumentEmailLog)
                                    .where(
                                        DocumentEmailLog.id == email_log_id,
                                        DocumentEmailLog.company_id == company.id,
                                    )
                                    .values(document_ref_id=existing_rem_id)
                                )
                                await run_uninterruptible(db.commit())
                    skipped.append(item.document_id)
                    continue
                except Exception:
                    logger.warning(
                        "Post-send reminder persistence failed for company_id=%s document_id=%s",
                        company.id,
                        item.document_id,
                    )
                    if reminder_uploaded_keys and not reminder_committed:
                        await bilag_service.cleanup_orphan_blobs(
                            db, storage, reminder_uploaded_keys
                        )
                    else:
                        with contextlib.suppress(Exception):
                            await db.rollback()
                    with contextlib.suppress(Exception):
                        await db.refresh(company)
                    skipped.append(item.document_id)
                    continue
                except BaseException:
                    if reminder_uploaded_keys and not reminder_committed:
                        await bilag_service.cleanup_orphan_blobs(
                            db, storage, reminder_uploaded_keys
                        )
                    raise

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

        return AutoPurringRunResult(
            as_of_date=as_of,
            created=tuple(created),
            skipped_document_ids=tuple(skipped),
            skipped_missing_email_document_ids=tuple(skipped_missing_email),
        )
    return AutoPurringRunResult(as_of_date=as_of, created=(), skipped_document_ids=())
