"""Time entry CRUD and period/invoice mutability locks.

Extracted from :mod:`myntos.domain.timer.service` so project management,
billing, duration precision, and time-entry mutations each live in focused
modules. All public symbols are re-exported from :mod:`myntos.domain.timer.service`.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final, cast

from sqlalchemy import CursorResult, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc
from myntos.domain.identity.models import User
from myntos.domain.ledger.models import Company
from myntos.domain.timer.duration import (
    compute_duration_seconds_from_range,
    entry_hours_from_seconds,
    hours_to_seconds,
    minutes_to_seconds,
    parse_duration_to_seconds,
    resolve_entry_duration,
    validate_duration_seconds,
)
from myntos.domain.timer.errors import (
    EntryAlreadyInvoicedError,
    InvalidTimerDataError,
    ProjectInactiveError,
    TimeEntryNotFoundError,
    TimesheetPeriodLockedError,
)
from myntos.domain.timer.models import (
    LOCKED_TIMESHEET_STATUSES,
    ProjectMilestoneInvoice,
    ProjectRebillExpense,
    TimeEntry,
    TimeEntryKind,
    TimesheetPeriod,
)

ZERO = Decimal("0.00")


# Sentinel so PATCH callers can distinguish omitted fields from explicit ``None``.
class _Unset:
    pass


UNSET: Final[_Unset] = _Unset()


async def _lock_and_check_periods(
    db: AsyncSession,
    *,
    company: Company,
    checks: list[tuple[int | None, int | None, date]],
    explicit_period_ids: list[int] | None = None,
    lock_periods: bool = True,
) -> None:
    """Lock overlapping timesheet periods in ascending id order and reject locked ones.

    Locking overlapping periods (including ``INNSENDT`` rows) before mutating or
    inserting a ``TimeEntry`` serializes entry CRUD against concurrent
    ``approve_timesheet_period`` calls without inverting the canonical
    ``TimesheetPeriod -> TimeEntry`` lock order.
    """
    from myntos.domain.lonn.models import Employee

    employee_ids_to_lookup = {emp_id for emp_id, _, _ in checks if emp_id is not None}
    user_ids_to_lookup = {uid for emp_id, uid, _ in checks if emp_id is None and uid is not None}
    linked_user_by_emp: dict[int, int] = {}
    if employee_ids_to_lookup:
        rows = (
            await db.execute(
                select(Employee.id, Employee.user_id).where(
                    Employee.company_id == company.id,
                    Employee.id.in_(sorted(employee_ids_to_lookup)),
                    Employee.user_id.is_not(None),
                )
            )
        ).all()
        for emp_id, emp_uid in rows:
            if emp_uid is not None:
                linked_user_by_emp[int(emp_id)] = int(emp_uid)

    linked_emp_by_user: dict[int, int] = {}
    if user_ids_to_lookup:
        user_emp_rows = (
            await db.execute(
                select(Employee.user_id, Employee.id).where(
                    Employee.company_id == company.id,
                    Employee.user_id.in_(sorted(user_ids_to_lookup)),
                )
            )
        ).all()
        for emp_uid, emp_id in user_emp_rows:
            if emp_uid is not None:
                linked_emp_by_user[int(emp_uid)] = int(emp_id)

    clauses: list[Any] = []
    if explicit_period_ids:
        clauses.append(TimesheetPeriod.id.in_(sorted(set(explicit_period_ids))))

    for emp_id, uid, worked_on in checks:
        date_overlap = (TimesheetPeriod.period_start <= worked_on) & (
            TimesheetPeriod.period_end >= worked_on
        )
        if emp_id is not None:
            clauses.append((TimesheetPeriod.employee_id == emp_id) & date_overlap)
            # Also check contractor periods recorded before this user was linked
            # to an Employee profile so linking never reopens locked dates.
            linked_uid = linked_user_by_emp.get(emp_id)
            if linked_uid is not None:
                clauses.append(
                    (TimesheetPeriod.employee_id.is_(None))
                    & (TimesheetPeriod.user_id == linked_uid)
                    & date_overlap
                )
        elif uid is not None:
            clauses.append(
                (TimesheetPeriod.employee_id.is_(None))
                & (TimesheetPeriod.user_id == uid)
                & date_overlap
            )
            # Symmetrically check employee periods when an unlinked entry
            # belongs to a user who is now linked to an Employee profile, so
            # moving or mutating unlinked entries cannot bypass locked periods.
            linked_emp_id = linked_emp_by_user.get(uid)
            if linked_emp_id is not None:
                clauses.append((TimesheetPeriod.employee_id == linked_emp_id) & date_overlap)

    if not clauses:
        return

    stmt = (
        select(TimesheetPeriod)
        .where(TimesheetPeriod.company_id == company.id, or_(*clauses))
        .order_by(TimesheetPeriod.id.asc())
    )
    if lock_periods:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    overlapping = list(await db.scalars(stmt))
    for period in overlapping:
        if period.status in LOCKED_TIMESHEET_STATUSES:
            if period.employee_id is not None:
                raise TimesheetPeriodLockedError(
                    "timelisten for denne perioden er godkjent eller overført til lønn og er låst"
                )
            raise TimesheetPeriodLockedError("timelisten for denne perioden er godkjent og er låst")


async def assert_date_not_in_locked_period(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int | None,
    worked_on: date,
    user_id: int | None = None,
    lock_periods: bool = True,
) -> None:
    """Refuse edits/inserts/deletes when a date falls in a locked timesheet period."""
    await _lock_and_check_periods(
        db,
        company=company,
        checks=[(employee_id, user_id, worked_on)],
        lock_periods=lock_periods,
    )


async def _assert_entry_mutable(
    db: AsyncSession,
    *,
    company: Company,
    entry: TimeEntry,
    lock_periods: bool = False,
) -> None:
    """Check invoice lock, payroll transfer lock, and approved timesheet period lock."""
    if entry.invoiced_document_id is not None:
        raise EntryAlreadyInvoicedError(
            "timeregistreringen er allerede fakturert og kan ikke endres eller slettes"
        )
    if entry.payroll_run_id is not None:
        raise TimesheetPeriodLockedError(
            "timeregistreringen er allerede overført til lønn og kan ikke endres eller slettes"
        )
    if entry.timesheet_period_id is not None:
        period_status = await db.scalar(
            select(TimesheetPeriod.status).where(
                TimesheetPeriod.id == entry.timesheet_period_id,
                TimesheetPeriod.company_id == company.id,
            )
        )
        if period_status in LOCKED_TIMESHEET_STATUSES:
            raise TimesheetPeriodLockedError(
                "timeregistreringen tilhører en godkjent eller lønnsoverført timeliste og er låst"
            )
    await assert_date_not_in_locked_period(
        db,
        company=company,
        employee_id=entry.employee_id,
        user_id=entry.user_id,
        worked_on=entry.worked_on,
        lock_periods=lock_periods,
    )


async def get_time_entry(
    db: AsyncSession,
    *,
    company: Company,
    entry_id: int,
    for_update: bool = False,
) -> TimeEntry:
    """One time entry belonging to ``company``; another company's is 404."""
    from .service import _is_valid_pg_id

    if not _is_valid_pg_id(entry_id):
        raise TimeEntryNotFoundError("finner ikke timeregistreringen")
    stmt = (
        select(TimeEntry)
        .options(selectinload(TimeEntry.project), selectinload(TimeEntry.employee))
        .where(TimeEntry.id == entry_id, TimeEntry.company_id == company.id)
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    entry = await db.scalar(stmt)
    if entry is None:
        raise TimeEntryNotFoundError("finner ikke timeregistreringen")
    return entry


async def list_time_entries(
    db: AsyncSession,
    *,
    company: Company,
    project_id: int | None = None,
    employee_id: int | None = None,
    entry_kind: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    unbilled_only: bool = False,
    billable_only: bool = False,
    limit: int | None = None,
    offset: int = 0,
) -> list[TimeEntry]:
    """List time entries for ``company``, newest date first."""
    from .service import _require_employee, _validate_entry_kind, get_project

    query = (
        select(TimeEntry)
        .options(selectinload(TimeEntry.project), selectinload(TimeEntry.employee))
        .where(TimeEntry.company_id == company.id)
    )
    if project_id is not None:
        # Verify the project belongs to this company so a sibling id is never silently empty.
        await get_project(db, company=company, project_id=project_id)
        query = query.where(TimeEntry.project_id == project_id)
    if employee_id is not None:
        await _require_employee(db, company, employee_id)
        query = query.where(TimeEntry.employee_id == employee_id)
    if entry_kind is not None:
        query = query.where(TimeEntry.entry_kind == _validate_entry_kind(entry_kind))
    if date_from is not None:
        query = query.where(TimeEntry.worked_on >= date_from)
    if date_to is not None:
        query = query.where(TimeEntry.worked_on <= date_to)
    if unbilled_only:
        query = query.where(TimeEntry.invoiced_document_id.is_(None))
    if billable_only:
        query = query.where(TimeEntry.billable.is_(True))
    ordered = query.order_by(TimeEntry.worked_on.desc(), TimeEntry.id.desc())
    if offset > 0:
        ordered = ordered.offset(offset)
    if limit is not None:
        ordered = ordered.limit(limit)
    return list(await db.scalars(ordered))


async def create_time_entry(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    project_id: int,
    worked_on: date,
    hours: Decimal | None = None,
    activity: str,
    description: str = "",
    hourly_rate: Decimal | None = None,
    billable: bool = True,
    employee_id: int | None = None,
    started_at: datetime | None = None,
    ended_at: datetime | None = None,
    break_minutes: int = 0,
    entry_kind: str = TimeEntryKind.NORMAL.value,
    duration: str | None = None,
    duration_minutes: int | None = None,
    duration_seconds: int | None = None,
) -> TimeEntry:
    """Log hours against an active project in ``company`` with exact second precision."""
    from .service import (
        _check_timer_date,
        _quantize_2,
        _require_employee,
        _validate_break_minutes,
        _validate_entry_kind,
        get_project,
    )

    _check_timer_date(worked_on, field="dato")
    project = await get_project(db, company=company, project_id=project_id)
    if not project.active:
        raise ProjectInactiveError(
            f"prosjektet «{project.name}» er deaktivert. Aktiver det igjen før du fører timer"
        )

    if employee_id is not None:
        await _require_employee(db, company, employee_id)
    await assert_date_not_in_locked_period(
        db, company=company, employee_id=employee_id, worked_on=worked_on, user_id=user.id
    )

    checked_kind = _validate_entry_kind(entry_kind)
    checked_break = _validate_break_minutes(break_minutes)
    utc_start = as_utc(started_at) if started_at is not None else None
    utc_end = as_utc(ended_at) if ended_at is not None else None
    if utc_start is not None:
        _check_timer_date(utc_start.date(), field="starttidspunkt")
    if utc_end is not None:
        _check_timer_date(utc_end.date(), field="sluttidspunkt")
    if utc_start is not None and utc_end is not None and utc_end < utc_start:
        raise InvalidTimerDataError("sluttidspunkt kan ikke være før starttidspunkt")

    resolved_seconds = resolve_entry_duration(
        hours=hours,
        duration=duration,
        duration_minutes=duration_minutes,
        duration_seconds=duration_seconds,
        started_at=utc_start,
        ended_at=utc_end,
        break_minutes=checked_break,
    )
    checked_hours = entry_hours_from_seconds(resolved_seconds)

    resolved_rate = (
        project.default_hourly_rate
        if hourly_rate is None
        else _quantize_2(hourly_rate, field="timepris")
    )
    if resolved_rate < ZERO:
        raise InvalidTimerDataError("timeprisen kan ikke være negativ")

    cleaned_activity = activity.strip()
    if not cleaned_activity:
        raise InvalidTimerDataError("aktivitet må fylles ut")
    if len(cleaned_activity) > 80:
        raise InvalidTimerDataError("aktivitet kan ha høyst 80 tegn")

    cleaned_description = description.strip()
    if len(cleaned_description) > 500:
        raise InvalidTimerDataError("beskrivelsen kan ha høyst 500 tegn")

    entry = TimeEntry(
        company_id=company.id,
        project_id=project.id,
        user_id=user.id,
        employee_id=employee_id,
        worked_on=worked_on,
        started_at=utc_start,
        ended_at=utc_end,
        break_minutes=checked_break,
        hours=checked_hours,
        duration_seconds=resolved_seconds,
        hourly_rate=resolved_rate,
        billable=billable,
        entry_kind=checked_kind,
        activity=cleaned_activity,
        description=cleaned_description,
    )
    db.add(entry)
    await db.flush()
    return await get_time_entry(db, company=company, entry_id=entry.id)


async def update_time_entry(
    db: AsyncSession,
    *,
    company: Company,
    entry_id: int,
    worked_on: date | _Unset = UNSET,
    hours: Decimal | _Unset = UNSET,
    hourly_rate: Decimal | _Unset = UNSET,
    billable: bool | _Unset = UNSET,
    activity: str | _Unset = UNSET,
    description: str | _Unset = UNSET,
    employee_id: int | _Unset | None = UNSET,
    started_at: datetime | _Unset | None = UNSET,
    ended_at: datetime | _Unset | None = UNSET,
    break_minutes: int | _Unset = UNSET,
    entry_kind: str | _Unset = UNSET,
    duration: str | _Unset = UNSET,
    duration_minutes: int | _Unset = UNSET,
    duration_seconds: int | _Unset = UNSET,
    owner_check: Callable[[TimeEntry], bool] | None = None,
) -> TimeEntry:
    """Update an unbilled, unlocked time entry. Refuses with 409 once invoiced or locked."""
    from .service import (
        _check_timer_date,
        _quantize_2,
        _require_employee,
        _validate_break_minutes,
        _validate_entry_kind,
    )

    if not isinstance(worked_on, _Unset):
        _check_timer_date(worked_on, field="dato")
    pre_entry = await get_time_entry(db, company=company, entry_id=entry_id)
    target_emp_id = pre_entry.employee_id if isinstance(employee_id, _Unset) else employee_id
    target_date = pre_entry.worked_on if isinstance(worked_on, _Unset) else worked_on
    if not isinstance(employee_id, _Unset) and employee_id is not None:
        await _require_employee(db, company, employee_id)

    # Lock overlapping TimesheetPeriod rows BEFORE locking TimeEntry FOR UPDATE
    # to preserve canonical TimesheetPeriod -> TimeEntry lock order.
    period_checks = [(pre_entry.employee_id, pre_entry.user_id, pre_entry.worked_on)]
    if target_emp_id != pre_entry.employee_id or target_date != pre_entry.worked_on:
        period_checks.append((target_emp_id, pre_entry.user_id, target_date))
    explicit_pids = (
        [pre_entry.timesheet_period_id] if pre_entry.timesheet_period_id is not None else None
    )
    await _lock_and_check_periods(
        db,
        company=company,
        checks=period_checks,
        explicit_period_ids=explicit_pids,
        lock_periods=True,
    )

    entry = await get_time_entry(db, company=company, entry_id=entry_id, for_update=True)
    if owner_check is not None and not owner_check(entry):
        raise TimeEntryNotFoundError("finner ikke timeregistreringen")
    await _assert_entry_mutable(db, company=company, entry=entry, lock_periods=False)

    target_emp_id = entry.employee_id if isinstance(employee_id, _Unset) else employee_id
    target_date = entry.worked_on if isinstance(worked_on, _Unset) else worked_on
    if target_emp_id != entry.employee_id or target_date != entry.worked_on:
        await assert_date_not_in_locked_period(
            db,
            company=company,
            employee_id=target_emp_id,
            user_id=entry.user_id,
            worked_on=target_date,
            lock_periods=False,
        )

    emp_changed = target_emp_id != entry.employee_id
    date_changed = target_date != entry.worked_on
    if entry.timesheet_period_id is not None and (emp_changed or date_changed):
        if emp_changed:
            entry.timesheet_period_id = None
        else:
            linked_period = await db.scalar(
                select(TimesheetPeriod).where(
                    TimesheetPeriod.id == entry.timesheet_period_id,
                    TimesheetPeriod.company_id == company.id,
                )
            )
            if linked_period is None or not (
                linked_period.period_start <= target_date <= linked_period.period_end
            ):
                entry.timesheet_period_id = None

    if not isinstance(employee_id, _Unset):
        entry.employee_id = employee_id
    if not isinstance(worked_on, _Unset):
        entry.worked_on = worked_on

    explicit_duration_updates = sum(
        not isinstance(val, _Unset) for val in (hours, duration, duration_minutes, duration_seconds)
    )
    if explicit_duration_updates > 1:
        raise InvalidTimerDataError(
            "oppgi bare en varighetsangivelse: enten hours, duration eller duration_minutes"
        )
    if not isinstance(duration_seconds, _Unset):
        new_seconds = validate_duration_seconds(duration_seconds)
        entry.duration_seconds = new_seconds
        entry.hours = entry_hours_from_seconds(new_seconds)
    elif not isinstance(duration, _Unset):
        new_seconds = parse_duration_to_seconds(duration)
        entry.duration_seconds = new_seconds
        entry.hours = entry_hours_from_seconds(new_seconds)
    elif not isinstance(duration_minutes, _Unset):
        new_seconds = minutes_to_seconds(duration_minutes)
        entry.duration_seconds = new_seconds
        entry.hours = entry_hours_from_seconds(new_seconds)
    elif not isinstance(hours, _Unset):
        new_seconds = hours_to_seconds(hours)
        entry.duration_seconds = new_seconds
        entry.hours = entry_hours_from_seconds(new_seconds)

    if not isinstance(hourly_rate, _Unset):
        rate = _quantize_2(hourly_rate, field="timepris")
        if rate < ZERO:
            raise InvalidTimerDataError("timeprisen kan ikke være negativ")
        entry.hourly_rate = rate

    if not isinstance(billable, _Unset):
        entry.billable = billable

    if not isinstance(entry_kind, _Unset):
        entry.entry_kind = _validate_entry_kind(entry_kind)

    if not isinstance(break_minutes, _Unset):
        entry.break_minutes = _validate_break_minutes(break_minutes)

    new_start = (
        entry.started_at
        if isinstance(started_at, _Unset)
        else (as_utc(started_at) if started_at is not None else None)
    )
    new_end = (
        entry.ended_at
        if isinstance(ended_at, _Unset)
        else (as_utc(ended_at) if ended_at is not None else None)
    )
    if new_start is not None:
        _check_timer_date(new_start.date(), field="starttidspunkt")
    if new_end is not None:
        _check_timer_date(new_end.date(), field="sluttidspunkt")
    if new_start is not None and new_end is not None and new_end < new_start:
        raise InvalidTimerDataError("sluttidspunkt kan ikke være før starttidspunkt")
    entry.started_at = new_start
    entry.ended_at = new_end
    range_or_break_changed = (
        not isinstance(started_at, _Unset)
        or not isinstance(ended_at, _Unset)
        or not isinstance(break_minutes, _Unset)
    )
    if (
        range_or_break_changed
        and explicit_duration_updates == 0
        and new_start is not None
        and new_end is not None
    ):
        recomputed = compute_duration_seconds_from_range(
            started_at=new_start,
            ended_at=new_end,
            break_minutes=entry.break_minutes,
        )
        entry.duration_seconds = recomputed
        entry.hours = entry_hours_from_seconds(recomputed)

    if not isinstance(activity, _Unset):
        cleaned_activity = activity.strip()
        if not cleaned_activity:
            raise InvalidTimerDataError("aktivitet må fylles ut")
        if len(cleaned_activity) > 80:
            raise InvalidTimerDataError("aktivitet kan ha høyst 80 tegn")
        entry.activity = cleaned_activity

    if not isinstance(description, _Unset):
        cleaned_description = description.strip()
        if len(cleaned_description) > 500:
            raise InvalidTimerDataError("beskrivelsen kan ha høyst 500 tegn")
        entry.description = cleaned_description

    await db.flush()
    return await get_time_entry(db, company=company, entry_id=entry.id)


async def release_entries_for_credited_invoice(
    db: AsyncSession,
    *,
    company_id: int,
    document_id: int,
) -> int:
    """Unlock billed time entries and outlays when their invoice is fully credited.

    Clears ``invoiced_document_id`` and ``invoiced_at`` strictly within
    ``company_id`` so the hours can be corrected or re-billed on a new invoice.
    Payroll transfer and approved-timesheet locks remain enforced independently.
    """
    result = await db.execute(
        update(TimeEntry)
        .where(
            TimeEntry.company_id == company_id,
            TimeEntry.invoiced_document_id == document_id,
        )
        .values(invoiced_document_id=None, invoiced_at=None)
        .execution_options(synchronize_session="fetch")
    )
    await db.execute(
        update(ProjectRebillExpense)
        .where(
            ProjectRebillExpense.company_id == company_id,
            ProjectRebillExpense.invoiced_document_id == document_id,
        )
        .values(invoiced_document_id=None, invoiced_at=None)
        .execution_options(synchronize_session="fetch")
    )
    await db.flush()
    return int(cast(CursorResult[Any], result).rowcount or 0)


async def reassign_entries_for_redated_invoice(
    db: AsyncSession,
    *,
    company_id: int,
    from_document_id: int,
    to_document_id: int,
    invoiced_at: datetime | None = None,
) -> int:
    """Move billed time entries, outlays, and fixed-price milestones to a replacement invoice.

    Changing an issued invoice's date (or retroactively re-invoicing with VAT via
    etterfakturering) credits the original document and issues a replacement
    invoice atomically. Reassigning ``invoiced_document_id`` and
    ``ProjectMilestoneInvoice.sales_document_id`` keeps those hours, outlays,
    and fixed-price a-konto milestones tied to the replacement invoice so they
    cannot be edited, deleted, or billed a second time.
    """
    values: dict[str, Any] = {"invoiced_document_id": to_document_id}
    if invoiced_at is not None:
        values["invoiced_at"] = invoiced_at
    result = await db.execute(
        update(TimeEntry)
        .where(
            TimeEntry.company_id == company_id,
            TimeEntry.invoiced_document_id == from_document_id,
        )
        .values(**values)
        .execution_options(synchronize_session="fetch")
    )
    await db.execute(
        update(ProjectRebillExpense)
        .where(
            ProjectRebillExpense.company_id == company_id,
            ProjectRebillExpense.invoiced_document_id == from_document_id,
        )
        .values(**values)
        .execution_options(synchronize_session="fetch")
    )
    await db.execute(
        update(ProjectMilestoneInvoice)
        .where(
            ProjectMilestoneInvoice.company_id == company_id,
            ProjectMilestoneInvoice.sales_document_id == from_document_id,
        )
        .values(sales_document_id=to_document_id)
        .execution_options(synchronize_session="fetch")
    )
    await db.flush()
    return int(cast(CursorResult[Any], result).rowcount or 0)


async def delete_time_entry(
    db: AsyncSession,
    *,
    company: Company,
    entry_id: int,
    owner_check: Callable[[TimeEntry], bool] | None = None,
) -> None:
    """Delete an unbilled, unlocked time entry. Refuses with 409 once invoiced or locked."""
    pre_entry = await get_time_entry(db, company=company, entry_id=entry_id)
    explicit_pids = (
        [pre_entry.timesheet_period_id] if pre_entry.timesheet_period_id is not None else None
    )
    await _lock_and_check_periods(
        db,
        company=company,
        checks=[(pre_entry.employee_id, pre_entry.user_id, pre_entry.worked_on)],
        explicit_period_ids=explicit_pids,
        lock_periods=True,
    )
    entry = await get_time_entry(db, company=company, entry_id=entry_id, for_update=True)
    if owner_check is not None and not owner_check(entry):
        raise TimeEntryNotFoundError("finner ikke timeregistreringen")
    await _assert_entry_mutable(db, company=company, entry=entry, lock_periods=False)
    await db.delete(entry)
    await db.flush()
