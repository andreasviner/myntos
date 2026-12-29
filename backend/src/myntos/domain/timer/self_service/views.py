"""Self-scoped weekly grid, period submission, personal summary, and non-financial CSV."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import date, timedelta
from decimal import ROUND_HALF_UP

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import OSLO as _OSLO_TZ
from myntos.core.clock import utc_now
from myntos.core.holidays import norwegian_public_holidays
from myntos.domain.identity.models import User
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import quantize_money as _q2
from myntos.domain.lonn.models import Employee
from myntos.domain.timer import service as timer_service
from myntos.domain.timer import timelister as timelister_service
from myntos.domain.timer.duration import hours_to_signed_seconds, seconds_to_hours_2dp
from myntos.domain.timer.errors import InvalidTimerDataError, TimesheetStateError
from myntos.domain.timer.models import (
    LOCKED_TIMESHEET_STATUSES,
    VALID_TIMESHEET_STATUSES,
    TimeEntry,
    TimesheetPeriod,
    TimesheetStatus,
)

from ._types import (
    _AML_DAILY_LIMIT_SECONDS,
    _AML_WEEKLY_LIMIT_SECONDS,
    _DEFAULT_WEEKLY_HOURS,
    _MAX_PERIOD_DAYS,
    _TWO_DECIMALS,
    _WORKDAYS_PER_WEEK,
    ZERO,
    SelfProjectSummaryRow,
    SelfSummaryView,
    SelfWeeklyDayView,
    SelfWeeklyTimesheetView,
    _own_entry_clause,
    resolve_own_employee,
)


async def _load_own_overlapping_periods(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    own_emp_id: int | None,
    week_start: date,
    week_end: date,
) -> tuple[timelister_service.TimesheetPeriodOverview | None, frozenset[date]]:
    """Return the primary overlapping period and the exact set of locked dates in the week."""
    if own_emp_id is not None:
        owner_filter = or_(
            TimesheetPeriod.employee_id == own_emp_id,
            (TimesheetPeriod.employee_id.is_(None) & (TimesheetPeriod.user_id == user_id)),
        )
    else:
        owner_filter = TimesheetPeriod.employee_id.is_(None) & (TimesheetPeriod.user_id == user_id)
    overlapping = list(
        await db.scalars(
            select(TimesheetPeriod)
            .options(selectinload(TimesheetPeriod.employee))
            .where(
                TimesheetPeriod.company_id == company.id,
                owner_filter,
                TimesheetPeriod.period_start <= week_end,
                TimesheetPeriod.period_end >= week_start,
            )
            .order_by(TimesheetPeriod.period_start.desc(), TimesheetPeriod.id.desc())
        )
    )
    if not overlapping:
        return None, frozenset()
    primary = (await timelister_service._enrich_periods(db, company, [overlapping[0]]))[0]
    locked_days: set[date] = set()
    for p in overlapping:
        if p.status in LOCKED_TIMESHEET_STATUSES:
            clamped_start = max(week_start, p.period_start)
            clamped_end = min(week_end, p.period_end)
            cursor = clamped_start
            while cursor <= clamped_end:
                locked_days.add(cursor)
                cursor += timedelta(days=1)
    return primary, frozenset(locked_days)


async def get_self_weekly_timesheet(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    week_date: date | None = None,
) -> SelfWeeklyTimesheetView:
    """Build the caller's own Monday-Sunday weekly grid with holidays, flexitime & aml warnings."""
    ref_date = week_date if week_date is not None else utc_now().astimezone(_OSLO_TZ).date()
    timer_service._check_timer_date(ref_date, field="dato")
    week_start = ref_date - timedelta(days=ref_date.weekday())
    week_end = week_start + timedelta(days=6)
    iso_year, iso_week, _ = week_start.isocalendar()

    own_emp = await resolve_own_employee(db, company_id=company.id, user_id=user.id)
    own_emp_id = own_emp.id if own_emp is not None else None
    display_name = own_emp.full_name if own_emp is not None else user.full_name
    normal_hours_per_week = _DEFAULT_WEEKLY_HOURS
    flexitime_opening = ZERO

    if own_emp_id is not None:
        settings_view = await timelister_service.get_employee_time_settings(
            db,
            company=company,
            employee_id=own_emp_id,
            period_start=week_start,
            period_end=week_end,
        )
        normal_hours_per_week = settings_view.normal_hours_per_week
        flexitime_opening = settings_view.flexitime_opening_hours

    history_entries = list(
        await db.scalars(
            select(TimeEntry)
            .options(selectinload(TimeEntry.project), selectinload(TimeEntry.employee))
            .where(
                TimeEntry.company_id == company.id,
                _own_entry_clause(user.id, own_emp_id),
                TimeEntry.worked_on <= week_end,
            )
            .order_by(TimeEntry.worked_on.asc(), TimeEntry.id.asc())
        )
    )

    expected_per_workday = (normal_hours_per_week / _WORKDAYS_PER_WEEK).quantize(
        _TWO_DECIMALS, rounding=ROUND_HALF_UP
    )
    expected_per_workday_s = hours_to_signed_seconds(expected_per_workday)
    by_date: dict[date, list[TimeEntry]] = defaultdict(list)
    for entry in history_entries:
        by_date[entry.worked_on].append(entry)

    # Cumulative flexitime balance through week_end (summed in exact seconds).
    running_flex_seconds = hours_to_signed_seconds(flexitime_opening)
    for day_date, day_entries in sorted(by_date.items()):
        breakdown = timelister_service._summarize_entries(day_entries)
        holidays = norwegian_public_holidays(day_date.year)
        is_workday = day_date.weekday() < 5 and day_date not in holidays
        expected_s = expected_per_workday_s if is_workday else 0
        running_flex_seconds += timelister_service._day_flex_delta_seconds(
            normal_seconds=breakdown.normal_duration_seconds,
            avspasering_seconds=breakdown.avspasering_duration_seconds,
            expected_seconds=expected_s,
        )

    days: list[SelfWeeklyDayView] = []
    week_entries: list[TimeEntry] = []
    week_flex_delta_seconds = 0
    warnings: list[str] = []

    for offset in range(7):
        current = week_start + timedelta(days=offset)
        holidays = norwegian_public_holidays(current.year)
        holiday_name = holidays.get(current)
        is_holiday = holiday_name is not None
        day_entries = by_date.get(current, [])
        week_entries.extend(day_entries)
        breakdown = timelister_service._summarize_entries(day_entries)
        is_workday = offset < 5 and not is_holiday
        expected_d = expected_per_workday if is_workday else ZERO
        expected_s = expected_per_workday_s if is_workday else 0
        day_flex_s = timelister_service._day_flex_delta_seconds(
            normal_seconds=breakdown.normal_duration_seconds,
            avspasering_seconds=breakdown.avspasering_duration_seconds,
            expected_seconds=expected_s,
        )
        week_flex_delta_seconds += day_flex_s
        if breakdown.total_worked_duration_seconds > _AML_DAILY_LIMIT_SECONDS:
            warnings.append(
                f"{current.strftime('%d.%m.%Y')}: {breakdown.total_worked_hours} t overstiger "
                "alminnelig arbeidstid 9 t/dag (aml. § 10-4)."
            )
        days.append(
            SelfWeeklyDayView(
                worked_on=current,
                weekday_index=offset,
                is_public_holiday=is_holiday,
                holiday_name=holiday_name,
                expected_hours=expected_d,
                normal_hours=breakdown.normal_hours,
                overtime_50_hours=breakdown.overtime_50_hours,
                overtime_100_hours=breakdown.overtime_100_hours,
                evening_weekend_hours=breakdown.evening_weekend_hours,
                avspasering_hours=breakdown.avspasering_hours,
                total_worked_hours=breakdown.total_worked_hours,
                flex_delta_hours=seconds_to_hours_2dp(day_flex_s),
                entries=tuple(day_entries),
                total_worked_duration_seconds=breakdown.total_worked_duration_seconds,
            )
        )

    week_totals = timelister_service._summarize_entries(week_entries)
    if week_totals.total_worked_duration_seconds > _AML_WEEKLY_LIMIT_SECONDS:
        warnings.append(
            f"Uke {iso_week}: {week_totals.total_worked_hours} t overstiger alminnelig "
            "arbeidstid 40 t/uke (aml. § 10-4)."
        )

    period_overview, locked_dates = await _load_own_overlapping_periods(
        db,
        company=company,
        user_id=user.id,
        own_emp_id=own_emp_id,
        week_start=week_start,
        week_end=week_end,
    )

    delta_vs_normal_s = week_totals.total_worked_duration_seconds - hours_to_signed_seconds(
        normal_hours_per_week
    )
    return SelfWeeklyTimesheetView(
        company_id=company.id,
        user_id=user.id,
        employee_id=own_emp_id,
        display_name=display_name,
        iso_year=iso_year,
        iso_week=iso_week,
        week_start=week_start,
        week_end=week_end,
        normal_hours_per_week=_q2(normal_hours_per_week),
        total_worked_hours=week_totals.total_worked_hours,
        normal_hours=week_totals.normal_hours,
        overtime_50_hours=week_totals.overtime_50_hours,
        overtime_100_hours=week_totals.overtime_100_hours,
        evening_weekend_hours=week_totals.evening_weekend_hours,
        avspasering_hours=week_totals.avspasering_hours,
        delta_vs_normal_hours=seconds_to_hours_2dp(delta_vs_normal_s),
        week_flex_delta_hours=seconds_to_hours_2dp(week_flex_delta_seconds),
        flexitime_opening_hours=_q2(flexitime_opening),
        flexitime_balance_hours=seconds_to_hours_2dp(running_flex_seconds),
        warnings=tuple(warnings),
        period=period_overview,
        days=tuple(days),
        total_worked_duration_seconds=week_totals.total_worked_duration_seconds,
        locked_dates=locked_dates,
    )


async def list_self_timesheet_periods(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    status_filter: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[timelister_service.TimesheetPeriodOverview]:
    """List strictly the caller's own timesheet periods (payroll-linked or contractor)."""
    own_emp = await resolve_own_employee(db, company_id=company.id, user_id=user.id)
    own_emp_id = own_emp.id if own_emp is not None else None
    if own_emp_id is not None:
        owner_filter = or_(
            TimesheetPeriod.employee_id == own_emp_id,
            (TimesheetPeriod.employee_id.is_(None) & (TimesheetPeriod.user_id == user.id)),
        )
    else:
        owner_filter = TimesheetPeriod.employee_id.is_(None) & (TimesheetPeriod.user_id == user.id)

    query = (
        select(TimesheetPeriod)
        .options(selectinload(TimesheetPeriod.employee))
        .where(TimesheetPeriod.company_id == company.id, owner_filter)
    )
    if status_filter is not None:
        cleaned = status_filter.strip().lower()
        if cleaned not in VALID_TIMESHEET_STATUSES:
            raise InvalidTimerDataError(
                "ugyldig statusfilter. Velg utkast, innsendt, godkjent, avvist eller overfort_lonn"
            )
        query = query.where(TimesheetPeriod.status == cleaned)
    if date_from is not None:
        query = query.where(TimesheetPeriod.period_end >= date_from)
    if date_to is not None:
        query = query.where(TimesheetPeriod.period_start <= date_to)

    periods = list(
        await db.scalars(
            query.order_by(TimesheetPeriod.period_start.desc(), TimesheetPeriod.id.desc())
        )
    )
    return await timelister_service._enrich_periods(db, company, periods)


async def _submit_linked_employee_period(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    own_emp: Employee,
    period_start: date,
    period_end: date,
) -> timelister_service.TimesheetPeriodOverview:
    # Lock Employee first (matching submit_timesheet_period), then lock any
    # overlapping periods in id ASC order before adopting unlinked entries
    # so locked contractor periods are never bypassed or mutated.
    await db.execute(
        select(Employee.id)
        .where(Employee.id == own_emp.id, Employee.company_id == company.id)
        .with_for_update()
    )
    overlapping_periods = list(
        await db.scalars(
            select(TimesheetPeriod)
            .where(
                TimesheetPeriod.company_id == company.id,
                or_(
                    TimesheetPeriod.employee_id == own_emp.id,
                    TimesheetPeriod.employee_id.is_(None) & (TimesheetPeriod.user_id == user.id),
                ),
                TimesheetPeriod.period_start <= period_end,
                TimesheetPeriod.period_end >= period_start,
            )
            .order_by(TimesheetPeriod.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    has_exact_emp_period = any(
        existing.employee_id == own_emp.id
        and existing.period_start == period_start
        and existing.period_end == period_end
        for existing in overlapping_periods
    )
    promoted_contractor_period_id: int | None = None
    for existing in overlapping_periods:
        if existing.employee_id is None:
            # Promote an exact-match draft/rejected contractor period created
            # before the user was linked to an Employee so resubmission works.
            if (
                not has_exact_emp_period
                and promoted_contractor_period_id is None
                and existing.period_start == period_start
                and existing.period_end == period_end
                and existing.status in (TimesheetStatus.UTKAST.value, TimesheetStatus.AVVIST.value)
            ):
                existing.employee_id = own_emp.id
                promoted_contractor_period_id = existing.id
                await db.flush()
                continue
            raise TimesheetStateError(
                "det finnes allerede en overlappende timelisteperiode "
                f"({existing.period_start.isoformat()} - {existing.period_end.isoformat()})"
            )
    # Adopt unlinked (or promoted-period) non-payroll contractor entries in the date range.
    adopt_period_clause = (
        or_(
            TimeEntry.timesheet_period_id.is_(None),
            TimeEntry.timesheet_period_id == promoted_contractor_period_id,
        )
        if promoted_contractor_period_id is not None
        else TimeEntry.timesheet_period_id.is_(None)
    )
    unlinked_entries = list(
        await db.scalars(
            select(TimeEntry)
            .where(
                TimeEntry.company_id == company.id,
                TimeEntry.user_id == user.id,
                TimeEntry.employee_id.is_(None),
                adopt_period_clause,
                TimeEntry.payroll_run_id.is_(None),
                TimeEntry.worked_on >= period_start,
                TimeEntry.worked_on <= period_end,
            )
            .order_by(TimeEntry.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    for entry in unlinked_entries:
        entry.employee_id = own_emp.id
    if unlinked_entries:
        await db.flush()
    return await timelister_service.submit_timesheet_period(
        db,
        company=company,
        user=user,
        employee_id=own_emp.id,
        period_start=period_start,
        period_end=period_end,
    )


async def submit_self_timesheet_period(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    period_start: date,
    period_end: date,
) -> timelister_service.TimesheetPeriodOverview:
    """Submit caller's own timesheet period for approval (with or without Employee row)."""
    timer_service._check_timer_date(period_start, field="startdato")
    timer_service._check_timer_date(period_end, field="sluttdato")
    if period_end < period_start:
        raise InvalidTimerDataError("sluttdato kan ikke være før startdato")
    if (period_end - period_start).days > _MAX_PERIOD_DAYS:
        raise InvalidTimerDataError(
            f"en timelisteperiode kan dekke høyst {_MAX_PERIOD_DAYS} dager om gangen"
        )
    own_emp = await resolve_own_employee(db, company_id=company.id, user_id=user.id)
    if own_emp is not None:
        return await _submit_linked_employee_period(
            db,
            company=company,
            user=user,
            own_emp=own_emp,
            period_start=period_start,
            period_end=period_end,
        )

    # Contractor / non-payroll time-logger path (employee_id=None, user_id=user.id).
    # Serialize overlapping/duplicate contractor period submissions (employee_id=None
    # bypasses standard PostgreSQL UNIQUE constraints because NULL != NULL).
    await timer_service._lock_open_company(db, company)

    # Re-check Employee link after acquiring the lock so a concurrent link cannot
    # produce overlapping contractor and employee periods for the same person.
    own_emp = await resolve_own_employee(db, company_id=company.id, user_id=user.id)
    if own_emp is not None:
        return await _submit_linked_employee_period(
            db,
            company=company,
            user=user,
            own_emp=own_emp,
            period_start=period_start,
            period_end=period_end,
        )

    overlapping = list(
        await db.scalars(
            select(TimesheetPeriod)
            .where(
                TimesheetPeriod.company_id == company.id,
                TimesheetPeriod.employee_id.is_(None),
                TimesheetPeriod.user_id == user.id,
                TimesheetPeriod.period_start <= period_end,
                TimesheetPeriod.period_end >= period_start,
            )
            .order_by(TimesheetPeriod.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    exact_period: TimesheetPeriod | None = None
    for existing in overlapping:
        if existing.period_start == period_start and existing.period_end == period_end:
            exact_period = existing
        else:
            raise TimesheetStateError(
                "det finnes allerede en overlappende timelisteperiode "
                f"({existing.period_start.isoformat()} - {existing.period_end.isoformat()})"
            )

    entries = list(
        await db.scalars(
            select(TimeEntry)
            .where(
                TimeEntry.company_id == company.id,
                TimeEntry.employee_id.is_(None),
                TimeEntry.user_id == user.id,
                TimeEntry.worked_on >= period_start,
                TimeEntry.worked_on <= period_end,
            )
            .order_by(TimeEntry.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    if not entries:
        raise InvalidTimerDataError("det finnes ingen timeregistreringer i valgt periode")

    now = utc_now()
    if exact_period is not None:
        if exact_period.status not in (TimesheetStatus.UTKAST.value, TimesheetStatus.AVVIST.value):
            raise TimesheetStateError(
                f"timelisteperioden er allerede i status «{exact_period.status}» og kan ikke "
                "sendes inn på nytt"
            )
        period = exact_period
        period.status = TimesheetStatus.INNSENDT.value
        period.submitted_at = now
        period.submitted_by_user_id = user.id
        period.rejection_reason = None
        period.approved_at = None
        period.approved_by_user_id = None
    else:
        period = TimesheetPeriod(
            company_id=company.id,
            employee_id=None,
            user_id=user.id,
            period_start=period_start,
            period_end=period_end,
            status=TimesheetStatus.INNSENDT.value,
            submitted_at=now,
            submitted_by_user_id=user.id,
            created_at=now,
        )
        db.add(period)
        await db.flush()

    for entry in entries:
        if entry.payroll_run_id is None:
            entry.timesheet_period_id = period.id
    await db.flush()

    loaded = await timelister_service.get_timesheet_period(db, company=company, period_id=period.id)
    return (await timelister_service._enrich_periods(db, company, [loaded]))[0]


async def get_self_summary(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    date_from: date,
    date_to: date,
) -> SelfSummaryView:
    """Aggregate the caller's own hours over ``[date_from, date_to]`` with zero financial data."""
    if date_to < date_from:
        raise InvalidTimerDataError("til-dato kan ikke være før fra-dato")
    own_emp = await resolve_own_employee(db, company_id=company.id, user_id=user.id)
    own_emp_id = own_emp.id if own_emp is not None else None
    entries = list(
        await db.scalars(
            select(TimeEntry)
            .options(selectinload(TimeEntry.project))
            .where(
                TimeEntry.company_id == company.id,
                _own_entry_clause(user.id, own_emp_id),
                TimeEntry.worked_on >= date_from,
                TimeEntry.worked_on <= date_to,
            )
            .order_by(TimeEntry.worked_on.asc(), TimeEntry.id.asc())
        )
    )
    totals = timelister_service._summarize_entries(entries)
    billable_seconds = sum(e.duration_seconds for e in entries if e.billable)
    billable_total = seconds_to_hours_2dp(billable_seconds)

    grouped: dict[int, list[TimeEntry]] = defaultdict(list)
    for entry in entries:
        grouped[entry.project_id].append(entry)

    by_project: list[SelfProjectSummaryRow] = []
    for pid, proj_entries in grouped.items():
        first = proj_entries[0]
        p_total_s = sum(e.duration_seconds for e in proj_entries)
        p_billable_s = sum(e.duration_seconds for e in proj_entries if e.billable)
        by_project.append(
            SelfProjectSummaryRow(
                project_id=pid,
                project_code=first.project.code,
                project_name=first.project.name,
                total_hours=seconds_to_hours_2dp(p_total_s),
                billable_hours=seconds_to_hours_2dp(p_billable_s),
                non_billable_hours=seconds_to_hours_2dp(p_total_s - p_billable_s),
                entry_count=len(proj_entries),
                total_duration_seconds=p_total_s,
                billable_duration_seconds=p_billable_s,
            )
        )
    by_project.sort(key=lambda r: (r.project_code, r.project_name))

    return SelfSummaryView(
        company_id=company.id,
        date_from=date_from,
        date_to=date_to,
        total_worked_hours=totals.total_worked_hours,
        normal_hours=totals.normal_hours,
        overtime_50_hours=totals.overtime_50_hours,
        overtime_100_hours=totals.overtime_100_hours,
        evening_weekend_hours=totals.evening_weekend_hours,
        avspasering_hours=totals.avspasering_hours,
        billable_hours=billable_total,
        entry_count=totals.entry_count,
        by_project=tuple(by_project),
        entries=tuple(entries),
        total_worked_duration_seconds=totals.total_worked_duration_seconds,
        billable_duration_seconds=billable_seconds,
    )


def render_self_summary_csv(summary: SelfSummaryView) -> bytes:
    """Render caller's own hours as Norwegian Excel CSV (UTF-8 BOM, ``;``): zero NOK/rates."""
    from myntos.domain.ledger.report_csv import _safe_text

    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(
        [
            "Dato",
            "Prosjektkode",
            "Prosjekt",
            "Aktivitet",
            "Timetype",
            "Timer",
            "Pause (min)",
            "Fakturerbar",
            "Beskrivelse",
        ]
    )
    for e in summary.entries:
        writer.writerow(
            [
                e.worked_on.isoformat(),
                _safe_text(e.project.code),
                _safe_text(e.project.name),
                _safe_text(e.activity),
                _safe_text(e.entry_kind),
                str(e.hours).replace(".", ","),
                str(e.break_minutes),
                "Ja" if e.billable else "Nei",
                _safe_text(e.description),
            ]
        )
    return ("\ufeff" + buf.getvalue()).encode("utf-8")
