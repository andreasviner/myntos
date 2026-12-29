"""Weekly timesheet grid, flexitime balance, and timesheet period approval workflow."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.identity.models import User
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import quantize_money as _q2
from myntos.domain.lonn.models import Employee
from myntos.domain.timer import service as timer_service
from myntos.domain.timer.duration import hours_to_signed_seconds, seconds_to_hours_2dp
from myntos.domain.timer.errors import (
    InvalidTimerDataError,
    TimesheetAlreadyTransferredError,
    TimesheetPeriodNotFoundError,
    TimesheetStateError,
)
from myntos.domain.timer.models import (
    VALID_TIMESHEET_STATUSES,
    TimeEntry,
    TimesheetPeriod,
    TimesheetStatus,
)

from ._common import (
    _DEFAULT_WEEKLY_HOURS,
    _MAX_PERIOD_DAYS,
    _OSLO_TZ,
    _TWO_DECIMALS,
    _WORKDAYS_PER_WEEK,
    ZERO,
    TimesheetPeriodOverview,
    WeeklyDaySummary,
    WeeklyTimesheetView,
    _day_flex_delta_seconds,
    _summarize_entries,
    logger,
)
from .settings import get_employee_time_settings


async def _enrich_periods(
    db: AsyncSession, company: Company, periods: Sequence[TimesheetPeriod]
) -> list[TimesheetPeriodOverview]:
    if not periods:
        return []
    user_ids = [
        uid
        for p in periods
        for uid in (p.user_id, p.submitted_by_user_id, p.approved_by_user_id)
        if uid is not None
    ]
    user_names = await timer_service.resolve_user_names(db, user_ids)

    min_start = min(p.period_start for p in periods)
    max_end = max(p.period_end for p in periods)
    emp_ids = sorted({p.employee_id for p in periods if p.employee_id is not None})
    contractor_uids = sorted(
        {p.user_id for p in periods if p.employee_id is None and p.user_id is not None}
    )

    entries_by_emp: dict[int, list[TimeEntry]] = defaultdict(list)
    if emp_ids:
        emp_entries = list(
            await db.scalars(
                select(TimeEntry).where(
                    TimeEntry.company_id == company.id,
                    TimeEntry.employee_id.in_(emp_ids),
                    TimeEntry.worked_on >= min_start,
                    TimeEntry.worked_on <= max_end,
                )
            )
        )
        for entry in emp_entries:
            if entry.employee_id is not None:
                entries_by_emp[entry.employee_id].append(entry)

    entries_by_user: dict[int, list[TimeEntry]] = defaultdict(list)
    if contractor_uids:
        user_entries = list(
            await db.scalars(
                select(TimeEntry).where(
                    TimeEntry.company_id == company.id,
                    TimeEntry.employee_id.is_(None),
                    TimeEntry.user_id.in_(contractor_uids),
                    TimeEntry.worked_on >= min_start,
                    TimeEntry.worked_on <= max_end,
                )
            )
        )
        for entry in user_entries:
            if entry.user_id is not None:
                entries_by_user[entry.user_id].append(entry)

    # Preserve historical totals for contractor periods whose user account was
    # GDPR-erased (both employee_id and user_id are NULL, linked via timesheet_period_id).
    erased_period_ids = sorted(
        {p.id for p in periods if p.employee_id is None and p.user_id is None}
    )
    entries_by_period: dict[int, list[TimeEntry]] = defaultdict(list)
    if erased_period_ids:
        erased_entries = list(
            await db.scalars(
                select(TimeEntry).where(
                    TimeEntry.company_id == company.id,
                    TimeEntry.timesheet_period_id.in_(erased_period_ids),
                    TimeEntry.worked_on >= min_start,
                    TimeEntry.worked_on <= max_end,
                )
            )
        )
        for entry in erased_entries:
            if entry.timesheet_period_id is not None:
                entries_by_period[entry.timesheet_period_id].append(entry)

    result: list[TimesheetPeriodOverview] = []
    for period in periods:
        if period.employee_id is not None:
            pool = entries_by_emp.get(period.employee_id, ())
            display_name = (
                period.employee.full_name
                if period.employee is not None
                else (
                    user_names.get(period.user_id, f"Ansatt #{period.employee_id}")
                    if period.user_id is not None
                    else f"Ansatt #{period.employee_id}"
                )
            )
        elif period.user_id is not None:
            pool = entries_by_user.get(period.user_id, ())
            display_name = user_names.get(period.user_id, "Bruker")
        else:
            pool = entries_by_period.get(period.id, ())
            display_name = "Slettet bruker"
        matching = [e for e in pool if period.period_start <= e.worked_on <= period.period_end]
        result.append(
            TimesheetPeriodOverview(
                period=period,
                employee_name=display_name,
                submitted_by_name=(
                    user_names.get(period.submitted_by_user_id)
                    if period.submitted_by_user_id is not None
                    else None
                ),
                approved_by_name=(
                    user_names.get(period.approved_by_user_id)
                    if period.approved_by_user_id is not None
                    else None
                ),
                hours=_summarize_entries(matching),
            )
        )
    return result


async def get_timesheet_period(
    db: AsyncSession,
    *,
    company: Company,
    period_id: int,
    populate_existing: bool = False,
) -> TimesheetPeriod:
    """Load one timesheet period strictly scoped to ``company``; 404 otherwise."""
    if not timer_service._is_valid_pg_id(period_id):
        raise TimesheetPeriodNotFoundError("finner ikke timelisteperioden")
    stmt = (
        select(TimesheetPeriod)
        .options(selectinload(TimesheetPeriod.employee).selectinload(Employee.employments))
        .where(TimesheetPeriod.id == period_id, TimesheetPeriod.company_id == company.id)
    )
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    period = await db.scalar(stmt)
    if period is None:
        raise TimesheetPeriodNotFoundError("finner ikke timelisteperioden")
    return period


# --- Weekly «Min uke» grid & flexitime balance ---------------------------------------


async def get_weekly_timesheet(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    employee_id: int | None = None,
    week_date: date | None = None,
) -> WeeklyTimesheetView:
    """Build Monday-Sunday weekly timesheet summary with overtime and running flexitime."""
    ref_date = week_date if week_date is not None else utc_now().astimezone(_OSLO_TZ).date()
    timer_service._check_timer_date(ref_date, field="dato")
    week_start = ref_date - timedelta(days=ref_date.weekday())
    week_end = week_start + timedelta(days=6)
    iso_year, iso_week, _ = week_start.isocalendar()

    employee_name: str | None = None
    normal_hours_per_week = _DEFAULT_WEEKLY_HOURS
    flexitime_opening = ZERO

    if employee_id is not None:
        settings_view = await get_employee_time_settings(
            db,
            company=company,
            employee_id=employee_id,
            period_start=week_start,
            period_end=week_end,
        )
        employee_name = settings_view.employee_name
        normal_hours_per_week = settings_view.normal_hours_per_week
        flexitime_opening = settings_view.flexitime_opening_hours

        history_entries = list(
            await db.scalars(
                select(TimeEntry)
                .options(selectinload(TimeEntry.project), selectinload(TimeEntry.employee))
                .where(
                    TimeEntry.company_id == company.id,
                    TimeEntry.employee_id == employee_id,
                    TimeEntry.worked_on <= week_end,
                )
                .order_by(TimeEntry.worked_on.asc(), TimeEntry.id.asc())
            )
        )
    else:
        history_entries = list(
            await db.scalars(
                select(TimeEntry)
                .options(selectinload(TimeEntry.project), selectinload(TimeEntry.employee))
                .where(
                    TimeEntry.company_id == company.id,
                    TimeEntry.user_id == user.id,
                    TimeEntry.employee_id.is_(None),
                    TimeEntry.worked_on <= week_end,
                )
                .order_by(TimeEntry.worked_on.asc(), TimeEntry.id.asc())
            )
        )

    expected_per_workday = (normal_hours_per_week / _WORKDAYS_PER_WEEK).quantize(
        _TWO_DECIMALS, rounding=ROUND_HALF_UP
    )

    by_date: dict[date, list[TimeEntry]] = defaultdict(list)
    for entry in history_entries:
        by_date[entry.worked_on].append(entry)

    # Cache Norwegian public holidays per year so flexitime matches self_service.py.
    from myntos.core.holidays import norwegian_public_holidays

    holiday_cache: dict[int, set[date]] = {}

    def _expected_for_day(d: date) -> Decimal:
        if d.weekday() >= 5:
            return ZERO
        holidays = holiday_cache.get(d.year)
        if holidays is None:
            holidays = set(norwegian_public_holidays(d.year))
            holiday_cache[d.year] = holidays
        return ZERO if d in holidays else expected_per_workday

    # Running cumulative flexitime balance through week_end (summed in exact seconds).
    running_flex_seconds = hours_to_signed_seconds(flexitime_opening)
    for day_date, day_entries in sorted(by_date.items()):
        breakdown = _summarize_entries(day_entries)
        expected_d = _expected_for_day(day_date)
        running_flex_seconds += _day_flex_delta_seconds(
            normal_seconds=breakdown.normal_duration_seconds,
            avspasering_seconds=breakdown.avspasering_duration_seconds,
            expected_seconds=hours_to_signed_seconds(expected_d),
        )

    days: list[WeeklyDaySummary] = []
    week_entries: list[TimeEntry] = []
    week_flex_delta_seconds = 0
    for offset in range(7):
        current = week_start + timedelta(days=offset)
        day_entries = by_date.get(current, [])
        week_entries.extend(day_entries)
        breakdown = _summarize_entries(day_entries)
        expected_d = _expected_for_day(current)
        day_flex_s = _day_flex_delta_seconds(
            normal_seconds=breakdown.normal_duration_seconds,
            avspasering_seconds=breakdown.avspasering_duration_seconds,
            expected_seconds=hours_to_signed_seconds(expected_d),
        )
        week_flex_delta_seconds += day_flex_s
        days.append(
            WeeklyDaySummary(
                worked_on=current,
                weekday_index=offset,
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

    week_totals = _summarize_entries(week_entries)
    period_overview: TimesheetPeriodOverview | None = None
    if employee_id is not None:
        overlapping = await db.scalar(
            select(TimesheetPeriod)
            .options(selectinload(TimesheetPeriod.employee))
            .where(
                TimesheetPeriod.company_id == company.id,
                TimesheetPeriod.employee_id == employee_id,
                TimesheetPeriod.period_start <= week_end,
                TimesheetPeriod.period_end >= week_start,
            )
            .order_by(TimesheetPeriod.period_start.desc(), TimesheetPeriod.id.desc())
        )
        if overlapping is not None:
            period_overview = (await _enrich_periods(db, company, [overlapping]))[0]
    else:
        overlapping = await db.scalar(
            select(TimesheetPeriod)
            .options(selectinload(TimesheetPeriod.employee))
            .where(
                TimesheetPeriod.company_id == company.id,
                TimesheetPeriod.employee_id.is_(None),
                TimesheetPeriod.user_id == user.id,
                TimesheetPeriod.period_start <= week_end,
                TimesheetPeriod.period_end >= week_start,
            )
            .order_by(TimesheetPeriod.period_start.desc(), TimesheetPeriod.id.desc())
        )
        if overlapping is not None:
            period_overview = (await _enrich_periods(db, company, [overlapping]))[0]

    delta_vs_normal_s = week_totals.total_worked_duration_seconds - hours_to_signed_seconds(
        normal_hours_per_week
    )
    return WeeklyTimesheetView(
        company_id=company.id,
        employee_id=employee_id,
        employee_name=employee_name,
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
        period=period_overview,
        days=tuple(days),
        total_worked_duration_seconds=week_totals.total_worked_duration_seconds,
    )


# --- Timesheet Period Workflow: List, Submit, Approve, Reject ------------------------


async def list_timesheet_periods(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int | None = None,
    status_filter: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> list[TimesheetPeriodOverview]:
    """List company timesheet periods, newest period first."""
    query = (
        select(TimesheetPeriod)
        .options(selectinload(TimesheetPeriod.employee))
        .where(TimesheetPeriod.company_id == company.id)
    )
    if employee_id is not None:
        await timer_service._require_employee(db, company, employee_id)
        query = query.where(TimesheetPeriod.employee_id == employee_id)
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

    ordered = query.order_by(TimesheetPeriod.period_start.desc(), TimesheetPeriod.id.desc())
    if offset > 0:
        ordered = ordered.offset(offset)
    if limit is not None:
        ordered = ordered.limit(limit)
    periods = list(await db.scalars(ordered))
    return await _enrich_periods(db, company, periods)


async def submit_timesheet_period(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    employee_id: int,
    period_start: date,
    period_end: date,
) -> TimesheetPeriodOverview:
    """Submit an employee's timesheet period for manager approval."""
    employee = await timer_service._require_employee(db, company, employee_id)
    timer_service._check_timer_date(period_start, field="startdato")
    timer_service._check_timer_date(period_end, field="sluttdato")
    if period_end < period_start:
        raise InvalidTimerDataError("sluttdato kan ikke være før startdato")
    if (period_end - period_start).days > _MAX_PERIOD_DAYS:
        raise InvalidTimerDataError(
            f"en timelisteperiode kan dekke høyst {_MAX_PERIOD_DAYS} dager om gangen"
        )

    # Serialize overlapping/duplicate period submissions per employee.
    await db.execute(
        select(Employee.id)
        .where(Employee.id == employee.id, Employee.company_id == company.id)
        .with_for_update()
    )

    # Check overlaps across both employee periods and any contractor periods
    # recorded before this user was linked to an Employee profile.
    owner_clause = TimesheetPeriod.employee_id == employee.id
    if employee.user_id is not None:
        owner_clause = or_(
            owner_clause,
            TimesheetPeriod.employee_id.is_(None) & (TimesheetPeriod.user_id == employee.user_id),
        )

    overlapping = list(
        await db.scalars(
            select(TimesheetPeriod)
            .options(selectinload(TimesheetPeriod.employee))
            .where(
                TimesheetPeriod.company_id == company.id,
                owner_clause,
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
        if (
            existing.employee_id == employee.id
            and existing.period_start == period_start
            and existing.period_end == period_end
        ):
            exact_period = existing
        else:
            raise TimesheetStateError(
                "det finnes allerede en overlappende timelisteperiode for denne ansatte "
                f"({existing.period_start.isoformat()} - {existing.period_end.isoformat()})"
            )

    entries = list(
        await db.scalars(
            select(TimeEntry)
            .where(
                TimeEntry.company_id == company.id,
                TimeEntry.employee_id == employee.id,
                TimeEntry.worked_on >= period_start,
                TimeEntry.worked_on <= period_end,
            )
            .order_by(TimeEntry.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    if not entries:
        raise InvalidTimerDataError(
            "det finnes ingen timeregistreringer for den ansatte i valgt periode"
        )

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
            employee_id=employee.id,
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

    loaded = await get_timesheet_period(db, company=company, period_id=period.id)
    return (await _enrich_periods(db, company, [loaded]))[0]


async def approve_timesheet_period(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    period_id: int,
) -> TimesheetPeriodOverview:
    """Approve a submitted timesheet period and lock its entries against edits/deletes."""
    if not timer_service._is_valid_pg_id(period_id):
        raise TimesheetPeriodNotFoundError("finner ikke timelisteperioden")
    await db.execute(
        select(TimesheetPeriod.id)
        .where(TimesheetPeriod.id == period_id, TimesheetPeriod.company_id == company.id)
        .with_for_update()
    )
    period = await get_timesheet_period(
        db, company=company, period_id=period_id, populate_existing=True
    )
    if period.status != TimesheetStatus.INNSENDT.value:
        raise TimesheetStateError(
            f"bare innsendte timelister kan godkjennes (nåværende status: «{period.status}»)"
        )

    owner_user_id: int | None = None
    if period.employee_id is not None:
        owner_user_id = await db.scalar(
            select(Employee.user_id).where(
                Employee.id == period.employee_id,
                Employee.company_id == company.id,
            )
        )
    if owner_user_id is None:
        owner_user_id = period.user_id
    if owner_user_id == user.id:
        from myntos.domain.identity.access import Permission, has_permission
        from myntos.domain.identity.errors import PermissionDeniedError
        from myntos.domain.identity.models import CompanyMembership

        other_managers = list(
            await db.scalars(
                select(CompanyMembership)
                .join(User, User.id == CompanyMembership.user_id)
                .where(
                    CompanyMembership.company_id == company.id,
                    CompanyMembership.user_id != user.id,
                    User.is_active.is_(True),
                    User.deleted_at.is_(None),
                )
            )
        )
        if any(has_permission(m.role, Permission.LEDGER_CLOSE) for m in other_managers):
            raise PermissionDeniedError(
                "du kan ikke godkjenne din egen timeliste når selskapet har en annen leder"
            )

    # Link any entries in the date window that were added prior to approval.
    if period.employee_id is not None:
        entry_filter = TimeEntry.employee_id == period.employee_id
    elif period.user_id is not None:
        entry_filter = (TimeEntry.employee_id.is_(None)) & (TimeEntry.user_id == period.user_id)
    else:
        entry_filter = TimeEntry.timesheet_period_id == period.id

    entries = list(
        await db.scalars(
            select(TimeEntry)
            .where(
                TimeEntry.company_id == company.id,
                entry_filter,
                TimeEntry.worked_on >= period.period_start,
                TimeEntry.worked_on <= period.period_end,
                TimeEntry.payroll_run_id.is_(None),
            )
            .order_by(TimeEntry.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    if not entries:
        raise InvalidTimerDataError(
            "timelisteperioden inneholder ingen timeregistreringer å godkjenne"
        )
    for entry in entries:
        entry.timesheet_period_id = period.id

    period.status = TimesheetStatus.GODKJENT.value
    period.approved_at = utc_now()
    period.approved_by_user_id = user.id
    period.rejection_reason = None
    await db.flush()

    loaded = await get_timesheet_period(db, company=company, period_id=period.id)
    return (await _enrich_periods(db, company, [loaded]))[0]


async def reject_timesheet_period(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    period_id: int,
    reason: str,
) -> TimesheetPeriodOverview:
    """Reject a submitted or approved (not yet transferred) timesheet with a written reason."""
    cleaned_reason = reason.strip()
    if len(cleaned_reason) < 3:
        raise InvalidTimerDataError(
            "avvisning av timeliste krever en skriftlig begrunnelse (minst 3 tegn)"
        )
    if len(cleaned_reason) > 1000:
        raise InvalidTimerDataError("begrunnelsen kan ha høyst 1000 tegn")

    if not timer_service._is_valid_pg_id(period_id):
        raise TimesheetPeriodNotFoundError("finner ikke timelisteperioden")
    await db.execute(
        select(TimesheetPeriod.id)
        .where(TimesheetPeriod.id == period_id, TimesheetPeriod.company_id == company.id)
        .with_for_update()
    )
    period = await get_timesheet_period(
        db, company=company, period_id=period_id, populate_existing=True
    )
    if period.status == TimesheetStatus.OVERFORT_LONN.value or period.payroll_run_id is not None:
        raise TimesheetAlreadyTransferredError(
            "timelisten er allerede overført til en lønnskjøring og kan ikke avvises"
        )
    if period.status not in (TimesheetStatus.INNSENDT.value, TimesheetStatus.GODKJENT.value):
        raise TimesheetStateError(f"timelisten i status «{period.status}» kan ikke avvises")

    period.status = TimesheetStatus.AVVIST.value
    period.rejection_reason = cleaned_reason
    period.approved_at = None
    period.approved_by_user_id = None
    await db.flush()
    logger.info(
        "Timesheet period %s rejected in company %s by user %s",
        period.id,
        company.id,
        user.id,
    )

    loaded = await get_timesheet_period(db, company=company, period_id=period.id)
    return (await _enrich_periods(db, company, [loaded]))[0]
