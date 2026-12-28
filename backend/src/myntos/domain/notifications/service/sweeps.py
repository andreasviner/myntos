"""Periodic deadline and PSD2 notification sweeps."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.schedule import is_oslo_quiet_hours, seconds_until_aligned_tick
from myntos.domain.identity.models import CompanyMembership, User
from myntos.domain.ledger.models import Company, FinancialYear
from myntos.domain.lonn.models import PayrollRun, PayrollRunStatus
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.models import MvaSecondNaering
from myntos.domain.mva.periods import PeriodType, parse_period_type
from myntos.domain.notifications import deadlines as deadline_rules
from myntos.domain.notifications.models import (
    DEFAULT_DEADLINE_STAGES_CSV,
    DeliveryStatus,
    NotificationCategory,
    NotificationPreference,
    PushDevice,
)

from ._common import (
    _FIRST_SWEEP_DELAY_SECONDS,
    SweepSummary,
    _category_enabled,
    _pkg_attr,
    _role_has_ledger_read,
    logger,
    parse_deadline_stages,
)
from .dispatch import _eligible_company_recipients, dispatch_to_recipient


def _mva_period_types_for_company(
    company: Company, second: MvaSecondNaering | None
) -> dict[str | None, PeriodType]:
    main_cat = naering_module.main_category(company)
    if main_cat is Meldingskategori.OMVENDT_AVGIFTSPLIKT:
        main_pt = PeriodType.TRE_MAANEDER
    else:
        main_pt = parse_period_type(company.vat_period_type)

    if second is None:
        return {None: main_pt}

    second_pt = parse_period_type(second.period_type)
    second_cat = (
        Meldingskategori.ALMINNELIG
        if main_cat is Meldingskategori.PRIMAERNAERING
        else Meldingskategori.PRIMAERNAERING
    )
    return {
        None: main_pt,
        main_cat.value: main_pt,
        second_cat.value: second_pt,
    }


async def sweep_deadlines(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> SweepSummary:
    """Evaluate statutory legal-document notifications for all companies with active devices."""
    cfg = settings or get_settings()
    if not cfg.push_notifications_enabled:
        return SweepSummary()

    # Fast-path: zero active push devices means zero deadline work needed.
    active_user_ids = list(
        await db.scalars(
            select(PushDevice.user_id)
            .join(User, User.id == PushDevice.user_id)
            .where(
                PushDevice.is_active.is_(True),
                User.is_active.is_(True),
                User.deleted_at.is_(None),
            )
            .distinct()
        )
    )
    if not active_user_ids:
        return SweepSummary()

    # Filter out users who disabled master or deadlines switch globally.
    prefs_by_user = {
        row.user_id: row
        for row in await db.scalars(
            select(NotificationPreference).where(
                NotificationPreference.user_id.in_(active_user_ids)
            )
        )
    }
    deadline_user_ids = [
        uid
        for uid in active_user_ids
        if _category_enabled(prefs_by_user.get(uid), NotificationCategory.DEADLINES)
    ]
    if not deadline_user_ids:
        return SweepSummary()

    # Find every open company that at least one eligible (non-employee) push user belongs to.
    membership_rows = (
        await db.execute(
            select(CompanyMembership.company_id, CompanyMembership.role)
            .join(Company, Company.id == CompanyMembership.company_id)
            .where(
                CompanyMembership.user_id.in_(deadline_user_ids),
                Company.closed_at.is_(None),
                Company.is_test.is_(False),
            )
        )
    ).all()
    company_ids = sorted(
        {int(cid) for cid, role_str in membership_rows if _role_has_ledger_read(role_str)}
    )
    if not company_ids:
        return SweepSummary()

    companies = list(
        await db.scalars(
            select(Company).where(
                Company.id.in_(company_ids),
                Company.closed_at.is_(None),
                Company.is_test.is_(False),
            )
        )
    )
    if not companies:
        return SweepSummary()

    current = now or utc_now()
    today_oslo = current.astimezone(deadline_rules.OSLO_TZ).date()

    # Constant-query batch computation of every company's deadlines and delivery state.
    from myntos.domain.frister import service as frister_service

    frister_by_company = await frister_service.for_companies(db, companies, today_oslo)

    # Batch-load supplemental facts for exact ``first_deliverable_at`` calculation.
    second_by_company = {
        row.company_id: row
        for row in await db.scalars(
            select(MvaSecondNaering).where(MvaSecondNaering.company_id.in_(company_ids))
        )
    }
    closed_years_by_company: dict[int, dict[int, datetime]] = {}
    for fy in await db.scalars(
        select(FinancialYear).where(
            FinancialYear.company_id.in_(company_ids),
            FinancialYear.closed_at.is_not(None),
        )
    ):
        if fy.closed_at is not None:
            closed_years_by_company.setdefault(fy.company_id, {})[fy.year] = fy.closed_at

    payroll_posted_by_company: dict[int, dict[tuple[int, int], datetime]] = {}
    payroll_rows = (
        await db.execute(
            select(
                PayrollRun.company_id,
                PayrollRun.year,
                PayrollRun.month,
                func.min(PayrollRun.posted_at),
            )
            .where(
                PayrollRun.company_id.in_(company_ids),
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                PayrollRun.posted_at.is_not(None),
            )
            .group_by(PayrollRun.company_id, PayrollRun.year, PayrollRun.month)
        )
    ).all()
    for cid, yr, mo, first_posted in payroll_rows:
        if first_posted is not None:
            payroll_posted_by_company.setdefault(int(cid), {})[(int(yr), int(mo))] = first_posted

    # Precompute per-company deadline items before entering the per-company
    # commit loop so committing one company never expires ORM attributes on
    # sibling Company rows when expire_on_commit=True.
    company_work: list[tuple[int, list[deadline_rules.DueDeadlineNotification]]] = []
    for company in companies:
        frister = frister_by_company.get(company.id)
        if frister is None or not frister.frister:
            continue
        ctx = deadline_rules.CompanyDeadlineContext(
            company_id=company.id,
            wound_up_on=company.wound_up_on,
            mva_period_types=_mva_period_types_for_company(
                company, second_by_company.get(company.id)
            ),
            year_closed_at=closed_years_by_company.get(company.id, {}),
            payroll_posted_at=payroll_posted_by_company.get(company.id, {}),
        )
        due_items: list[deadline_rules.DueDeadlineNotification] = []
        for frist in frister.frister:
            due_items.extend(deadline_rules.evaluate_due_for_frist(frist, ctx, now=current))
        if due_items:
            company_work.append((company.id, due_items))

    dispatch_fn = _pkg_attr("dispatch_to_recipient", dispatch_to_recipient)
    sent_count = 0
    skipped_count = 0
    failed_count = 0

    for company_id, due_items in company_work:
        company_sent = 0
        company_skipped = 0
        company_failed = 0
        try:
            recipients = await _eligible_company_recipients(
                db,
                company_id,
                category=NotificationCategory.DEADLINES,
            )
            if not recipients:
                continue

            for item in due_items:
                for rec in recipients:
                    selected_stages = parse_deadline_stages(
                        DEFAULT_DEADLINE_STAGES_CSV
                        if rec.prefs is None
                        else rec.prefs.deadline_stages
                    )
                    if item.stage.value not in selected_stages:
                        continue
                    payload = deadline_rules.build_deadline_payload(
                        item,
                        language=rec.user.preferred_language,
                        now=current,
                        allow_time_sensitive=rec.allow_time_sensitive,
                    )
                    dedupe_key = f"user:{rec.user.id}:{item.event_key}"
                    status = await dispatch_fn(
                        db,
                        user_id=rec.user.id,
                        company_id=company_id,
                        devices=rec.devices,
                        payload=payload,
                        category=NotificationCategory.DEADLINES,
                        dedupe_key=dedupe_key,
                        settings=cfg,
                    )
                    if status is DeliveryStatus.SENT:
                        company_sent += 1
                    elif status is DeliveryStatus.FAILED:
                        company_failed += 1
                    else:
                        company_skipped += 1
            # Commit per company so a failure on a later company never rolls
            # back already-sent delivery deduplication logs and triggers
            # duplicate pushes on the next sweep.
            await db.commit()
            sent_count += company_sent
            skipped_count += company_skipped
            failed_count += company_failed
        except Exception as exc:
            await db.rollback()
            failed_count += 1
            logger.warning(
                "Deadline notification sweep failed for company %d: %s",
                company_id,
                type(exc).__name__,
                exc_info=True,
            )

    return SweepSummary(
        companies_checked=len(companies),
        notifications_sent=sent_count,
        notifications_skipped=skipped_count,
        notifications_failed=failed_count,
    )


async def sweep_once(
    sessions: async_sessionmaker[AsyncSession],
    *,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> SweepSummary:
    """Run one deadline (push + EEA email), PSD2 unpaid-invoice, and bill notification sweep."""
    from myntos.domain.notifications import (
        email_reminders,
        psd2_planned_payments,
        psd2_unpaid,
    )
    from myntos.domain.notifications import (
        mva_threshold as mva_threshold_notifications,
    )

    current = now or utc_now()
    sweep_deadlines_fn = _pkg_attr("sweep_deadlines", sweep_deadlines)
    async with sessions() as db:
        # Commit each sweep independently so a failure in a later sweep can
        # never roll back delivery deduplication logs already sent earlier.
        deadline_summary = await sweep_deadlines_fn(db, now=current, settings=settings)
        await db.commit()
        email_summary = await email_reminders.sweep_deadline_emails(
            db,
            now=current,
            settings=settings,
        )
        await db.commit()
        unpaid_summary = await psd2_unpaid.sweep_unpaid_invoices(
            db,
            now=current,
            settings=settings,
        )
        await db.commit()
        bill_summary = await psd2_planned_payments.sweep_unplanned_bills(
            db,
            now=current,
            settings=settings,
        )
        await db.commit()
        mva_threshold_sent = await mva_threshold_notifications.sweep_mva_thresholds(
            db,
            now=current,
            settings=settings,
        )
        await db.commit()
        return SweepSummary(
            companies_checked=max(
                deadline_summary.companies_checked,
                email_summary.companies_checked,
                unpaid_summary.companies_checked,
                bill_summary.supplier_due_companies_checked,
            ),
            notifications_sent=(
                deadline_summary.notifications_sent
                + unpaid_summary.notifications_sent
                + bill_summary.supplier_due_notifications_sent
                + mva_threshold_sent
            ),
            notifications_skipped=(
                deadline_summary.notifications_skipped + unpaid_summary.notifications_skipped
            ),
            notifications_failed=(
                deadline_summary.notifications_failed + unpaid_summary.notifications_failed
            ),
            unpaid_companies_checked=unpaid_summary.companies_checked,
            unpaid_notifications_sent=unpaid_summary.notifications_sent,
            supplier_due_companies_checked=bill_summary.supplier_due_companies_checked,
            supplier_due_notifications_sent=bill_summary.supplier_due_notifications_sent,
            deadline_email_companies_checked=email_summary.companies_checked,
            deadline_emails_sent=email_summary.emails_sent,
            deadline_emails_skipped=email_summary.emails_skipped,
            deadline_emails_failed=email_summary.emails_failed,
        )


async def sweep_regularly(
    sessions_factory: Callable[[], async_sessionmaker[AsyncSession]]
    | async_sessionmaker[AsyncSession],
) -> None:
    """Periodic background task evaluating statutory deadline notifications."""
    get_settings_fn = _pkg_attr("get_settings", get_settings)
    interval = get_settings_fn().notification_sweep_interval_seconds
    if interval <= 0:
        return

    first_delay = _pkg_attr("_FIRST_SWEEP_DELAY_SECONDS", _FIRST_SWEEP_DELAY_SECONDS)
    await asyncio.sleep(first_delay)
    while True:
        get_settings_fn = _pkg_attr("get_settings", get_settings)
        interval = get_settings_fn().notification_sweep_interval_seconds
        if interval <= 0:
            return
        try:
            # No statutory deadline, overdue invoice, or bill due reminder window
            # opens overnight (22:00-07:00 Europe/Oslo), so skip DB queries in
            # quiet hours to let serverless Postgres stay suspended overnight.
            if not is_oslo_quiet_hours():
                sessions = (
                    sessions_factory()
                    if callable(sessions_factory)
                    and not isinstance(sessions_factory, async_sessionmaker)
                    else sessions_factory
                )
                sweep_once_fn = _pkg_attr("sweep_once", sweep_once)
                summary = await sweep_once_fn(sessions)
                if (
                    summary.notifications_sent
                    or summary.notifications_failed
                    or summary.deadline_emails_sent
                    or summary.deadline_emails_failed
                ):
                    logger.info(
                        "Notification sweep checked %d companies: push_sent=%d push_failed=%d "
                        "email_sent=%d email_failed=%d",
                        summary.companies_checked,
                        summary.notifications_sent,
                        summary.notifications_failed,
                        summary.deadline_emails_sent,
                        summary.deadline_emails_failed,
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "Notification deadline sweep failed: %s",
                type(exc).__name__,
                exc_info=True,
            )
        await asyncio.sleep(seconds_until_aligned_tick(interval))
