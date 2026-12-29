"""Allowed projects, self-scoped time entry CRUD, and copy-previous-week."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.holidays import norwegian_public_holidays
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import OrganizationRole, User
from myntos.domain.ledger.models import Company
from myntos.domain.timer import service as timer_service
from myntos.domain.timer.entries import _lock_and_check_periods
from myntos.domain.timer.errors import (
    InvalidTimerDataError,
    ProjectInactiveError,
    ProjectNotFoundError,
    TimeEntryNotFoundError,
)
from myntos.domain.timer.models import (
    Project,
    ProjectMember,
    TimeActivityPreset,
    TimeEntry,
    TimeEntryKind,
)

from ._types import (
    SelfActivityPresetView,
    SelfProjectView,
    _is_own_entry,
    _own_entry_clause,
    resolve_own_employee,
)


async def list_allowed_projects(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    role: OrganizationRole,
) -> list[SelfProjectView]:
    """Return active projects ``user`` is allowed to log hours on (strictly non-financial)."""
    projects = list(
        await db.scalars(
            select(Project)
            .where(Project.company_id == company.id, Project.active.is_(True))
            .order_by(Project.code.asc(), Project.id.asc())
        )
    )
    if not projects:
        return []

    is_manager = has_permission(role, Permission.LEDGER_CLOSE)
    if not is_manager:
        assigned_ids = set(
            await db.scalars(
                select(ProjectMember.project_id).where(
                    ProjectMember.company_id == company.id,
                    ProjectMember.user_id == user.id,
                )
            )
        )
        projects = [p for p in projects if not p.restrict_members or p.id in assigned_ids]

    presets = list(
        await db.scalars(
            select(TimeActivityPreset)
            .where(
                TimeActivityPreset.company_id == company.id,
                TimeActivityPreset.active.is_(True),
            )
            .order_by(TimeActivityPreset.sort_order.asc(), TimeActivityPreset.name.asc())
        )
    )
    global_presets = [
        SelfActivityPresetView(
            id=pr.id,
            project_id=None,
            name=pr.name,
            default_billable=pr.default_billable,
            sort_order=pr.sort_order,
        )
        for pr in presets
        if pr.project_id is None
    ]
    by_proj: dict[int, list[SelfActivityPresetView]] = defaultdict(list)
    for pr in presets:
        if pr.project_id is not None:
            by_proj[pr.project_id].append(
                SelfActivityPresetView(
                    id=pr.id,
                    project_id=pr.project_id,
                    name=pr.name,
                    default_billable=pr.default_billable,
                    sort_order=pr.sort_order,
                )
            )

    return [
        SelfProjectView(
            id=p.id,
            code=p.code,
            name=p.name,
            active=p.active,
            activities=tuple(by_proj.get(p.id, []) + global_presets),
        )
        for p in projects
    ]


async def assert_project_allowed(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    role: OrganizationRole,
    project_id: int,
) -> Project:
    """Return ``Project`` if active and accessible to ``user``, else 404 ``project_not_found``."""
    if not timer_service._is_valid_pg_id(project_id):
        raise ProjectNotFoundError("finner ikke prosjektet")
    project = await db.scalar(
        select(Project).where(Project.id == project_id, Project.company_id == company.id)
    )
    if project is None:
        raise ProjectNotFoundError("finner ikke prosjektet")
    if project.restrict_members and not has_permission(role, Permission.LEDGER_CLOSE):
        member_row = await db.scalar(
            select(ProjectMember.id).where(
                ProjectMember.company_id == company.id,
                ProjectMember.project_id == project.id,
                ProjectMember.user_id == user.id,
            )
        )
        if member_row is None:
            # 404 rather than 403 so restricted project IDs cannot be enumerated.
            raise ProjectNotFoundError("finner ikke prosjektet")
    if not project.active:
        raise ProjectInactiveError(
            f"prosjektet «{project.name}» er deaktivert og kan ikke føres timer på"
        )
    return project


async def create_self_time_entry(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    role: OrganizationRole,
    project_id: int,
    worked_on: date,
    hours: Decimal | None = None,
    activity: str,
    description: str = "",
    billable: bool = True,
    started_at: datetime | None = None,
    ended_at: datetime | None = None,
    break_minutes: int = 0,
    entry_kind: str = TimeEntryKind.NORMAL.value,
    duration: str | None = None,
    duration_minutes: int | None = None,
) -> TimeEntry:
    """Create a time entry strictly for ``user`` on an allowed active project (no rate override)."""
    await assert_project_allowed(db, company=company, user=user, role=role, project_id=project_id)
    own_emp = await resolve_own_employee(db, company_id=company.id, user_id=user.id)

    return await timer_service.create_time_entry(
        db,
        company=company,
        user=user,
        project_id=project_id,
        worked_on=worked_on,
        hours=hours,
        duration=duration,
        duration_minutes=duration_minutes,
        hourly_rate=None,  # Server derives rate internally; employee never sets or sees it.
        billable=billable,
        activity=activity,
        description=description,
        employee_id=own_emp.id if own_emp is not None else None,
        started_at=started_at,
        ended_at=ended_at,
        break_minutes=break_minutes,
        entry_kind=entry_kind,
    )


async def update_self_time_entry(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    role: OrganizationRole,
    entry_id: int,
    worked_on: date | timer_service._Unset = timer_service.UNSET,
    hours: Decimal | timer_service._Unset = timer_service.UNSET,
    billable: bool | timer_service._Unset = timer_service.UNSET,
    activity: str | timer_service._Unset = timer_service.UNSET,
    description: str | timer_service._Unset = timer_service.UNSET,
    started_at: datetime | timer_service._Unset | None = timer_service.UNSET,
    ended_at: datetime | timer_service._Unset | None = timer_service.UNSET,
    break_minutes: int | timer_service._Unset = timer_service.UNSET,
    entry_kind: str | timer_service._Unset = timer_service.UNSET,
    duration: str | timer_service._Unset = timer_service.UNSET,
    duration_minutes: int | timer_service._Unset = timer_service.UNSET,
) -> TimeEntry:
    """Edit an unbilled, unlocked time entry strictly owned by ``user``."""
    del role
    own_emp = await resolve_own_employee(db, company_id=company.id, user_id=user.id)
    own_emp_id = own_emp.id if own_emp is not None else None
    entry = await timer_service.get_time_entry(db, company=company, entry_id=entry_id)
    if not _is_own_entry(entry, user_id=user.id, own_emp_id=own_emp_id):
        raise TimeEntryNotFoundError("finner ikke timeregistreringen")

    # Delegate period locking to timer_service.update_time_entry so both source
    # and destination periods lock together in canonical TimesheetPeriod.id ASC order,
    # and re-verify ownership under TimeEntry FOR UPDATE against concurrent reassignments.
    return await timer_service.update_time_entry(
        db,
        company=company,
        entry_id=entry.id,
        worked_on=worked_on,
        hours=hours,
        duration=duration,
        duration_minutes=duration_minutes,
        hourly_rate=timer_service.UNSET,  # Never alter billing rate from self-service.
        billable=billable,
        activity=activity,
        description=description,
        employee_id=timer_service.UNSET,  # Never re-assign to another employee.
        started_at=started_at,
        ended_at=ended_at,
        break_minutes=break_minutes,
        entry_kind=entry_kind,
        owner_check=lambda locked: _is_own_entry(locked, user_id=user.id, own_emp_id=own_emp_id),
    )


async def delete_self_time_entry(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    entry_id: int,
) -> None:
    """Delete an unbilled, unlocked time entry strictly owned by ``user``."""
    own_emp = await resolve_own_employee(db, company_id=company.id, user_id=user.id)
    own_emp_id = own_emp.id if own_emp is not None else None
    entry = await timer_service.get_time_entry(db, company=company, entry_id=entry_id)
    if not _is_own_entry(entry, user_id=user.id, own_emp_id=own_emp_id):
        raise TimeEntryNotFoundError("finner ikke timeregistreringen")
    # timer_service.delete_time_entry locks overlapping periods in id ASC order
    # and re-verifies ownership under TimeEntry FOR UPDATE.
    await timer_service.delete_time_entry(
        db,
        company=company,
        entry_id=entry.id,
        owner_check=lambda locked: _is_own_entry(locked, user_id=user.id, own_emp_id=own_emp_id),
    )


async def copy_previous_week(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    role: OrganizationRole,
    target_week_date: date,
) -> list[TimeEntry]:
    """Copy the caller's own time entries from the prior ISO week (+7 days) into target week.

    Preserves exact ``duration_seconds`` on every copied entry, skips projects
    that are no longer active or accessible to ``user``, skips public holidays
    in the target week, and refuses if the target week is locked.
    """
    timer_service._check_timer_date(target_week_date, field="dato")
    week_start = target_week_date - timedelta(days=target_week_date.weekday())
    week_end = week_start + timedelta(days=6)
    prev_start = week_start - timedelta(days=7)
    prev_end = week_end - timedelta(days=7)

    own_emp = await resolve_own_employee(db, company_id=company.id, user_id=user.id)
    own_emp_id = own_emp.id if own_emp is not None else None

    # Lock all overlapping periods across the entire 7-day target week in a
    # single canonical TimesheetPeriod.id ASC query to avoid AB-BA deadlocks.
    await _lock_and_check_periods(
        db,
        company=company,
        checks=[(own_emp_id, user.id, week_start + timedelta(days=offset)) for offset in range(7)],
        lock_periods=True,
    )

    prev_entries = list(
        await db.scalars(
            select(TimeEntry)
            .options(selectinload(TimeEntry.project))
            .where(
                TimeEntry.company_id == company.id,
                _own_entry_clause(user.id, own_emp_id),
                TimeEntry.worked_on >= prev_start,
                TimeEntry.worked_on <= prev_end,
            )
            .order_by(TimeEntry.worked_on.asc(), TimeEntry.id.asc())
        )
    )
    if not prev_entries:
        raise InvalidTimerDataError("ingen timer funnet i forrige uke å kopiere")

    allowed_ids = {
        p.id for p in await list_allowed_projects(db, company=company, user=user, role=role)
    }
    created: list[TimeEntry] = []
    for src in prev_entries:
        if src.project_id not in allowed_ids:
            continue
        target_day = src.worked_on + timedelta(days=7)
        if target_day in norwegian_public_holidays(target_day.year):
            continue
        new_entry = await timer_service.create_time_entry(
            db,
            company=company,
            user=user,
            project_id=src.project_id,
            worked_on=target_day,
            duration_seconds=src.duration_seconds,
            hourly_rate=None,
            billable=src.billable,
            activity=src.activity,
            description=src.description,
            employee_id=own_emp_id,
            break_minutes=src.break_minutes,
            entry_kind=src.entry_kind,
        )
        created.append(new_entry)

    if not created:
        raise InvalidTimerDataError(
            "fant ingen aktive, tilgjengelige prosjekter eller arbeidsdager å kopiere fra "
            "forrige uke"
        )
    return created
