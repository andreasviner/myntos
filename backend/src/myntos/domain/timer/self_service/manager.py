"""Manager helpers for timelister: project ACLs, activity presets, bulk approve, and team view."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import OSLO as _OSLO_TZ
from myntos.core.clock import utc_now
from myntos.domain.identity.models import CompanyMembership, OrganizationRole, User
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import quantize_money as _q2
from myntos.domain.lonn.models import Employee
from myntos.domain.timer import service as timer_service
from myntos.domain.timer import timelister as timelister_service
from myntos.domain.timer.duration import seconds_to_hours_2dp
from myntos.domain.timer.errors import InvalidTimerDataError, ProjectNotFoundError
from myntos.domain.timer.models import (
    EmployeeTimeSettings,
    ProjectMember,
    TimeActivityPreset,
    TimeEntry,
    TimesheetPeriod,
    TimesheetStatus,
)

from ._types import (
    _DEFAULT_WEEKLY_HOURS,
    ProjectAccessView,
    ProjectMemberView,
    TeamMemberWeekRow,
    TeamWeeklyOverview,
)


async def get_project_access(
    db: AsyncSession, *, company: Company, project_id: int
) -> ProjectAccessView:
    """Read project member restriction flag and assigned users (manager-only)."""
    project = await timer_service.get_project(db, company=company, project_id=project_id)
    rows = (
        await db.execute(
            select(ProjectMember.user_id, User.full_name, User.email, CompanyMembership.role)
            .join(User, User.id == ProjectMember.user_id)
            .join(
                CompanyMembership,
                (CompanyMembership.company_id == company.id)
                & (CompanyMembership.user_id == ProjectMember.user_id),
            )
            .where(
                ProjectMember.company_id == company.id,
                ProjectMember.project_id == project.id,
            )
            .order_by(User.full_name.asc(), User.id.asc())
        )
    ).all()
    members = tuple(
        ProjectMemberView(
            user_id=int(uid),
            full_name=str(name),
            email=str(email),
            role=role.value if isinstance(role, OrganizationRole) else str(role),
        )
        for uid, name, email, role in rows
    )
    return ProjectAccessView(
        company_id=company.id,
        project_id=project.id,
        project_code=project.code,
        project_name=project.name,
        restrict_members=bool(project.restrict_members),
        members=members,
    )


async def set_project_access(
    db: AsyncSession,
    *,
    company: Company,
    project_id: int,
    restrict_members: bool,
    user_ids: Sequence[int],
) -> ProjectAccessView:
    """Update a project's member allow-list (validating every user belongs to ``company``)."""
    project = await timer_service.get_project(
        db, company=company, project_id=project_id, for_update=True
    )
    unique_ids = sorted(set(user_ids))
    if unique_ids:
        if any(not timer_service._is_valid_pg_id(uid) for uid in unique_ids):
            raise InvalidTimerDataError("en eller flere valgte brukere er ikke medlem av selskapet")
        valid_ids = set(
            await db.scalars(
                select(CompanyMembership.user_id).where(
                    CompanyMembership.company_id == company.id,
                    CompanyMembership.user_id.in_(unique_ids),
                )
            )
        )
        unknown = [uid for uid in unique_ids if uid not in valid_ids]
        if unknown:
            raise InvalidTimerDataError("en eller flere valgte brukere er ikke medlem av selskapet")

    project.restrict_members = restrict_members
    await db.execute(
        delete(ProjectMember).where(
            ProjectMember.company_id == company.id,
            ProjectMember.project_id == project.id,
        )
    )
    now = utc_now()
    for uid in unique_ids:
        db.add(
            ProjectMember(
                company_id=company.id,
                project_id=project.id,
                user_id=uid,
                created_at=now,
            )
        )
    await db.flush()
    return await get_project_access(db, company=company, project_id=project.id)


async def list_activity_presets(
    db: AsyncSession, *, company: Company, project_id: int | None = None
) -> list[TimeActivityPreset]:
    query = select(TimeActivityPreset).where(
        TimeActivityPreset.company_id == company.id,
        TimeActivityPreset.active.is_(True),
    )
    if project_id is not None:
        await timer_service.get_project(db, company=company, project_id=project_id)
        query = query.where(
            or_(
                TimeActivityPreset.project_id == project_id,
                TimeActivityPreset.project_id.is_(None),
            )
        )
    return list(
        await db.scalars(
            query.order_by(
                TimeActivityPreset.project_id.is_not(None).desc(),
                TimeActivityPreset.sort_order.asc(),
                TimeActivityPreset.name.asc(),
            )
        )
    )


async def create_activity_preset(
    db: AsyncSession,
    *,
    company: Company,
    name: str,
    project_id: int | None = None,
    default_billable: bool = True,
    sort_order: int = 0,
) -> TimeActivityPreset:
    cleaned = " ".join(name.split()).strip()
    if not cleaned:
        raise InvalidTimerDataError("aktivitetsnavn må fylles ut")
    if len(cleaned) > 80:
        raise InvalidTimerDataError("aktivitetsnavn kan ha høyst 80 tegn")
    if sort_order < 0:
        raise InvalidTimerDataError("sorteringsrekkefølge kan ikke være negativ")
    if project_id is not None:
        await timer_service.get_project(db, company=company, project_id=project_id)

    preset = TimeActivityPreset(
        company_id=company.id,
        project_id=project_id,
        name=cleaned,
        default_billable=default_billable,
        sort_order=sort_order,
        active=True,
        created_at=utc_now(),
    )
    db.add(preset)
    await db.flush()
    return preset


async def delete_activity_preset(db: AsyncSession, *, company: Company, preset_id: int) -> None:
    if not timer_service._is_valid_pg_id(preset_id):
        raise ProjectNotFoundError("finner ikke aktivitetsmalen")
    preset = await db.scalar(
        select(TimeActivityPreset).where(
            TimeActivityPreset.id == preset_id,
            TimeActivityPreset.company_id == company.id,
        )
    )
    if preset is None:
        raise ProjectNotFoundError("finner ikke aktivitetsmalen")
    await db.delete(preset)
    await db.flush()


async def bulk_approve_timesheet_periods(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    period_ids: Sequence[int],
) -> list[timelister_service.TimesheetPeriodOverview]:
    """Approve multiple submitted timesheet periods atomically inside one request."""
    # Lock and approve in ascending primary-key order so concurrent bulk
    # approvals with overlapping period lists can never AB-BA deadlock.
    unique_ids = sorted(set(period_ids))
    if not unique_ids:
        raise InvalidTimerDataError("velg minst en timeliste å godkjenne")
    results: list[timelister_service.TimesheetPeriodOverview] = []
    for pid in unique_ids:
        results.append(
            await timelister_service.approve_timesheet_period(
                db, company=company, user=user, period_id=pid
            )
        )
    return results


async def get_team_weekly_overview(
    db: AsyncSession,
    *,
    company: Company,
    week_date: date | None = None,
) -> TeamWeeklyOverview:
    """Manager overview of every team member's hours and submission status for one ISO week."""
    ref_date = week_date if week_date is not None else utc_now().astimezone(_OSLO_TZ).date()
    timer_service._check_timer_date(ref_date, field="dato")
    week_start = ref_date - timedelta(days=ref_date.weekday())
    week_end = week_start + timedelta(days=6)
    iso_year, iso_week, _ = week_start.isocalendar()

    member_rows = (
        await db.execute(
            select(CompanyMembership, User)
            .join(User, User.id == CompanyMembership.user_id)
            .where(CompanyMembership.company_id == company.id)
            .order_by(User.full_name.asc(), User.id.asc())
        )
    ).all()
    entries = list(
        await db.scalars(
            select(TimeEntry).where(
                TimeEntry.company_id == company.id,
                TimeEntry.worked_on >= week_start,
                TimeEntry.worked_on <= week_end,
            )
        )
    )
    periods = list(
        await db.scalars(
            select(TimesheetPeriod)
            .where(
                TimesheetPeriod.company_id == company.id,
                TimesheetPeriod.period_start <= week_end,
                TimesheetPeriod.period_end >= week_start,
            )
            .order_by(TimesheetPeriod.period_start.desc(), TimesheetPeriod.id.desc())
        )
    )

    # Include active employees plus any inactive employee who is still linked
    # to a company member or has logged hours / a timesheet period in this week,
    # so recently offboarded staff and historical weeks never show 0 hours or vanish.
    member_user_ids = sorted({int(usr.id) for _, usr in member_rows})
    referenced_emp_ids = sorted(
        {int(e.employee_id) for e in entries if e.employee_id is not None}
        | {int(p.employee_id) for p in periods if p.employee_id is not None}
    )
    emp_visibility = [Employee.is_active.is_(True)]
    if referenced_emp_ids:
        emp_visibility.append(Employee.id.in_(referenced_emp_ids))
    if member_user_ids:
        emp_visibility.append(Employee.user_id.in_(member_user_ids))

    employees = list(
        await db.scalars(
            select(Employee)
            .options(selectinload(Employee.employments))
            .where(Employee.company_id == company.id, or_(*emp_visibility))
            .order_by(Employee.full_name.asc(), Employee.id.asc())
        )
    )
    emp_by_user: dict[int, Employee] = {e.user_id: e for e in employees if e.user_id is not None}

    settings_rows = list(
        await db.scalars(
            select(EmployeeTimeSettings).where(EmployeeTimeSettings.company_id == company.id)
        )
    )
    normal_hours_by_emp = {
        int(row.employee_id): _q2(row.normal_hours_per_week) for row in settings_rows
    }

    seen_emp_ids: set[int] = set()
    rows: list[TeamMemberWeekRow] = []

    def _build_row(
        *,
        uid: int | None,
        emp: Employee | None,
        full_name: str,
        email: str | None,
        role: str | None,
    ) -> TeamMemberWeekRow:
        emp_id = emp.id if emp is not None else None
        matched_entries = [
            e
            for e in entries
            if (emp_id is not None and e.employee_id == emp_id)
            or (e.employee_id is None and uid is not None and e.user_id == uid)
        ]
        # Deduplicate in case both user_id and employee_id matched
        unique_entries = list({e.id: e for e in matched_entries}.values())
        breakdown = timelister_service._summarize_entries(unique_entries)
        matched_period = next(
            (
                p
                for p in periods
                if (emp_id is not None and p.employee_id == emp_id)
                or (p.employee_id is None and uid is not None and p.user_id == uid)
            ),
            None,
        )
        if emp is not None and emp.id in normal_hours_by_emp:
            expected_wk = normal_hours_by_emp[emp.id]
        elif emp is not None:
            expected_wk = timelister_service._default_weekly_hours_for_employee(
                emp, period_start=week_start, period_end=week_end
            )
        else:
            expected_wk = _DEFAULT_WEEKLY_HOURS
        ot_seconds = (
            breakdown.overtime_50_duration_seconds
            + breakdown.overtime_100_duration_seconds
            + breakdown.evening_weekend_duration_seconds
        )
        return TeamMemberWeekRow(
            user_id=uid,
            employee_id=emp_id,
            full_name=full_name,
            email=email,
            role=role,
            normal_hours_per_week=expected_wk,
            total_worked_hours=breakdown.total_worked_hours,
            normal_hours=breakdown.normal_hours,
            overtime_hours=seconds_to_hours_2dp(ot_seconds),
            avspasering_hours=breakdown.avspasering_hours,
            period_id=matched_period.id if matched_period is not None else None,
            period_status=matched_period.status if matched_period is not None else "ikke_sendt",
            total_worked_duration_seconds=breakdown.total_worked_duration_seconds,
        )

    for membership, usr in member_rows:
        emp = emp_by_user.get(usr.id)
        if emp is not None:
            seen_emp_ids.add(emp.id)
        rows.append(
            _build_row(
                uid=usr.id,
                emp=emp,
                full_name=usr.full_name,
                email=usr.email,
                role=membership.role.value,
            )
        )

    for emp in employees:
        if emp.id not in seen_emp_ids:
            rows.append(
                _build_row(
                    uid=emp.user_id,
                    emp=emp,
                    full_name=emp.full_name,
                    email=emp.email,
                    role=None,
                )
            )

    submitted_count = sum(1 for r in rows if r.period_status == TimesheetStatus.INNSENDT.value)
    approved_count = sum(
        1
        for r in rows
        if r.period_status in (TimesheetStatus.GODKJENT.value, TimesheetStatus.OVERFORT_LONN.value)
    )
    missing_count = sum(
        1 for r in rows if r.period_status in ("ikke_sendt", TimesheetStatus.UTKAST.value)
    )
    total_duration_seconds = sum(r.total_worked_duration_seconds for r in rows)
    total_hours = seconds_to_hours_2dp(total_duration_seconds)

    return TeamWeeklyOverview(
        company_id=company.id,
        iso_year=iso_year,
        iso_week=iso_week,
        week_start=week_start,
        week_end=week_end,
        submitted_count=submitted_count,
        approved_count=approved_count,
        missing_count=missing_count,
        total_hours=total_hours,
        members=tuple(rows),
        total_duration_seconds=total_duration_seconds,
    )
