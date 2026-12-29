"""Live clock-in / pause / resume / clock-out (stempling)."""

from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc, utc_now
from myntos.domain.identity.models import User
from myntos.domain.ledger.models import Company
from myntos.domain.lonn.models import Employee
from myntos.domain.timer import service as timer_service
from myntos.domain.timer.duration import MAX_DURATION_SECONDS
from myntos.domain.timer.errors import (
    ActiveClockExistsError,
    ActiveClockNotFoundError,
    InvalidTimerDataError,
    ProjectInactiveError,
)
from myntos.domain.timer.models import ActiveClockIn, TimeEntry, TimeEntryKind

from ._common import _OSLO_TZ, ZERO


async def _clock_owner_clause(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    employee_id: int | None,
) -> tuple[ColumnElement[bool], Employee | None, int | None]:
    """Build the unified owner predicate shared by ``get_active_clock`` and ``start_clock``.

    Returns ``(owner_clause, explicit_employee, linked_employee_id)``. Matching
    both linked ``Employee`` and pre-link ``user_id`` clocks consistently
    prevents linked users from seeing ``clock: null`` on ``GET /timer/stempling``
    while ``start`` refuses 409 ``active_clock_exists`` and ``stop`` returns 404.
    """
    if employee_id is not None:
        emp = await timer_service._require_employee(db, company, employee_id)
        if emp.user_id is not None:
            clause: ColumnElement[bool] = or_(
                ActiveClockIn.employee_id == employee_id,
                ActiveClockIn.employee_id.is_(None) & (ActiveClockIn.user_id == emp.user_id),
            )
        else:
            clause = ActiveClockIn.employee_id == employee_id
        return clause, emp, None

    linked_emp_id = await db.scalar(
        select(Employee.id).where(
            Employee.company_id == company.id,
            Employee.user_id == user.id,
        )
    )
    if linked_emp_id is not None:
        clause = or_(
            ActiveClockIn.employee_id == linked_emp_id,
            ActiveClockIn.employee_id.is_(None) & (ActiveClockIn.user_id == user.id),
        )
    else:
        clause = ActiveClockIn.employee_id.is_(None) & (ActiveClockIn.user_id == user.id)
    return clause, None, int(linked_emp_id) if linked_emp_id is not None else None


async def get_active_clock(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    employee_id: int | None = None,
) -> ActiveClockIn | None:
    """Return the active clock-in for ``employee_id`` (if given) or ``user`` in ``company``."""
    owner_clause, _, _ = await _clock_owner_clause(
        db, company=company, user=user, employee_id=employee_id
    )
    query = (
        select(ActiveClockIn)
        .options(selectinload(ActiveClockIn.project), selectinload(ActiveClockIn.employee))
        .where(ActiveClockIn.company_id == company.id, owner_clause)
    )
    row: ActiveClockIn | None = await db.scalar(
        query.order_by(ActiveClockIn.started_at.desc(), ActiveClockIn.id.desc())
    )
    return row


async def start_clock(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    project_id: int,
    activity: str,
    description: str = "",
    billable: bool = True,
    employee_id: int | None = None,
    entry_kind: str = TimeEntryKind.NORMAL.value,
    started_at: datetime | None = None,
) -> ActiveClockIn:
    """Start a live clock-in (stempling) on an active project."""
    project = await timer_service.get_project(db, company=company, project_id=project_id)
    if not project.active:
        raise ProjectInactiveError(
            f"prosjektet «{project.name}» er deaktivert. Aktiver det igjen før du stempler inn"
        )

    owner_clause, _, linked_emp_id = await _clock_owner_clause(
        db, company=company, user=user, employee_id=employee_id
    )

    resolved_started_at = as_utc(started_at) if started_at is not None else utc_now()
    timer_service._check_timer_date(resolved_started_at.date(), field="starttidspunkt")

    checked_kind = timer_service._validate_entry_kind(entry_kind)
    cleaned_activity = activity.strip()
    if not cleaned_activity:
        raise InvalidTimerDataError("aktivitet må fylles ut")
    if len(cleaned_activity) > 80:
        raise InvalidTimerDataError("aktivitet kan ha høyst 80 tegn")
    cleaned_desc = description.strip()
    if len(cleaned_desc) > 500:
        raise InvalidTimerDataError("beskrivelsen kan ha høyst 500 tegn")

    # Serialize concurrent clock-ins per employee (or per user for unlinked users)
    # before checking whether an active stopwatch already exists.
    if employee_id is not None:
        await db.execute(
            select(Employee.id)
            .where(Employee.id == employee_id, Employee.company_id == company.id)
            .with_for_update()
        )
    elif linked_emp_id is not None:
        await db.execute(
            select(Employee.id)
            .where(Employee.id == linked_emp_id, Employee.company_id == company.id)
            .with_for_update()
        )
    else:
        await db.execute(select(User.id).where(User.id == user.id).with_for_update())

    existing = await db.scalar(
        select(ActiveClockIn)
        .where(ActiveClockIn.company_id == company.id, owner_clause)
        .execution_options(populate_existing=True)
    )
    if existing is not None:
        raise ActiveClockExistsError(
            "det pågår allerede en aktiv stempling. Stopp den før du starter en ny"
        )

    clock = ActiveClockIn(
        company_id=company.id,
        user_id=user.id,
        employee_id=employee_id,
        project_id=project.id,
        activity=cleaned_activity,
        description=cleaned_desc,
        billable=billable,
        entry_kind=checked_kind,
        started_at=resolved_started_at,
    )
    db.add(clock)
    await db.flush()
    loaded = await db.scalar(
        select(ActiveClockIn)
        .options(selectinload(ActiveClockIn.project), selectinload(ActiveClockIn.employee))
        .where(ActiveClockIn.id == clock.id, ActiveClockIn.company_id == company.id)
    )
    assert loaded is not None  # noqa: S101 - just flushed
    return loaded


def clock_elapsed_seconds(clock: ActiveClockIn, *, now: datetime | None = None) -> int:
    """Compute active (non-paused) elapsed seconds for a live stopwatch."""
    ref = as_utc(now) if now is not None else utc_now()
    start = as_utc(clock.started_at)
    gross = max(0, int((ref - start).total_seconds()))
    paused = max(0, int(clock.paused_seconds or 0))
    if clock.paused_at is not None:
        paused += max(0, int((ref - as_utc(clock.paused_at)).total_seconds()))
    return max(0, gross - paused)


async def _load_clock_for_update(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    clock_id: int | None,
    employee_id: int | None,
    own_only: bool,
) -> ActiveClockIn | None:
    """Load and lock one active stopwatch, matching pre-link contractor clocks when ``own_only``."""
    if clock_id is not None:
        if not timer_service._is_valid_pg_id(clock_id):
            return None
        clock = await db.scalar(
            select(ActiveClockIn)
            .options(selectinload(ActiveClockIn.project), selectinload(ActiveClockIn.employee))
            .where(ActiveClockIn.id == clock_id, ActiveClockIn.company_id == company.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if clock is not None and own_only:
            is_own = (employee_id is not None and clock.employee_id == employee_id) or (
                clock.employee_id is None and clock.user_id == user.id
            )
            if not is_own:
                return None
        return clock

    clock = await get_active_clock(db, company=company, user=user, employee_id=employee_id)
    if clock is None:
        return None
    locked: ActiveClockIn | None = await db.scalar(
        select(ActiveClockIn)
        .options(selectinload(ActiveClockIn.project), selectinload(ActiveClockIn.employee))
        .where(ActiveClockIn.id == clock.id, ActiveClockIn.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return locked


async def pause_clock(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    clock_id: int | None = None,
    employee_id: int | None = None,
    own_only: bool = False,
) -> ActiveClockIn:
    """Pause a running live stopwatch without losing accumulated time."""
    clock = await _load_clock_for_update(
        db,
        company=company,
        user=user,
        clock_id=clock_id,
        employee_id=employee_id,
        own_only=own_only,
    )
    if clock is None:
        raise ActiveClockNotFoundError("finner ikke noen aktiv stempling å sette på pause")
    if clock.paused_at is not None:
        raise InvalidTimerDataError("stemplingen er allerede satt på pause")
    clock.paused_at = utc_now()
    await db.flush()
    return clock


async def resume_clock(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    clock_id: int | None = None,
    employee_id: int | None = None,
    own_only: bool = False,
) -> ActiveClockIn:
    """Resume a paused live stopwatch and accumulate its paused duration."""
    clock = await _load_clock_for_update(
        db,
        company=company,
        user=user,
        clock_id=clock_id,
        employee_id=employee_id,
        own_only=own_only,
    )
    if clock is None:
        raise ActiveClockNotFoundError("finner ikke noen aktiv stempling å gjenoppta")
    if clock.paused_at is None:
        raise InvalidTimerDataError("stemplingen er ikke satt på pause")
    now = utc_now()
    delta = max(0, int((now - as_utc(clock.paused_at)).total_seconds()))
    clock.paused_seconds = int(clock.paused_seconds or 0) + delta
    clock.paused_at = None
    await db.flush()
    return clock


async def stop_clock(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    clock_id: int | None = None,
    employee_id: int | None = None,
    break_minutes: int = 0,
    ended_at: datetime | None = None,
    activity: str | None = None,
    description: str | None = None,
    billable: bool | None = None,
    entry_kind: str | None = None,
    hourly_rate: Decimal | None = None,
    own_only: bool = False,
) -> TimeEntry:
    """Stop an active clock-in and persist a rounded ``Decimal`` :class:`TimeEntry`."""
    clock = await _load_clock_for_update(
        db,
        company=company,
        user=user,
        clock_id=clock_id,
        employee_id=employee_id,
        own_only=own_only,
    )
    if clock is None:
        raise ActiveClockNotFoundError("finner ikke noen aktiv stempling å stoppe")

    checked_break = timer_service._validate_break_minutes(break_minutes)
    start_utc = as_utc(clock.started_at)
    stop_utc = as_utc(ended_at) if ended_at is not None else utc_now()
    timer_service._check_timer_date(start_utc.date(), field="starttidspunkt")
    timer_service._check_timer_date(stop_utc.date(), field="sluttidspunkt")
    if stop_utc < start_utc:
        raise InvalidTimerDataError("sluttidspunkt kan ikke være før starttidspunkt")

    total_paused_seconds = Decimal(max(0, int(clock.paused_seconds or 0)))
    if clock.paused_at is not None:
        paused_since = as_utc(clock.paused_at)
        if stop_utc > paused_since:
            p_delta = stop_utc - paused_since
            total_paused_seconds += Decimal(
                p_delta.days * MAX_DURATION_SECONDS + p_delta.seconds
            ) + (Decimal(p_delta.microseconds) / Decimal(1_000_000))

    gross_delta = stop_utc - start_utc
    gross_seconds = Decimal(gross_delta.days * MAX_DURATION_SECONDS + gross_delta.seconds) + (
        Decimal(gross_delta.microseconds) / Decimal(1_000_000)
    )
    elapsed_seconds = gross_seconds - total_paused_seconds
    net_seconds = elapsed_seconds - (Decimal(checked_break) * Decimal("60"))
    if net_seconds <= ZERO:
        raise InvalidTimerDataError(
            "pausen kan ikke være lengre enn eller lik den stemplede arbeidstiden"
        )

    net_seconds_int = int(net_seconds.to_integral_value(rounding=ROUND_HALF_UP))
    if net_seconds_int <= 0:
        # Sub-second positive click still records minimum 1 second (and 0.01 h legacy column).
        net_seconds_int = 1
    if net_seconds_int > MAX_DURATION_SECONDS:
        raise InvalidTimerDataError(
            "stemplet tid overstiger 24 timer. Korriger sluttidspunkt eller pause"
        )

    worked_on = start_utc.astimezone(_OSLO_TZ).date()
    resolved_activity = activity if activity is not None else clock.activity
    resolved_desc = description if description is not None else clock.description
    resolved_billable = billable if billable is not None else clock.billable
    resolved_kind = entry_kind if entry_kind is not None else clock.entry_kind
    effective_break = checked_break + int(total_paused_seconds // Decimal("60"))
    effective_break = min(effective_break, 1440)

    # Preserve the clock owner's user_id when a manager stops a contractor's
    # (employee_id IS NULL) or colleague's clock so hours stay on the right person.
    entry_user = user
    if clock.user_id is not None and clock.user_id != user.id:
        clock_owner = await db.get(User, clock.user_id)
        if clock_owner is not None:
            entry_user = clock_owner

    resolved_employee_id = clock.employee_id
    if resolved_employee_id is None and employee_id is not None and (own_only or clock_id is None):
        resolved_employee_id = employee_id

    entry = await timer_service.create_time_entry(
        db,
        company=company,
        user=entry_user,
        project_id=clock.project_id,
        worked_on=worked_on,
        duration_seconds=net_seconds_int,
        hourly_rate=hourly_rate,
        billable=resolved_billable,
        activity=resolved_activity,
        description=resolved_desc,
        employee_id=resolved_employee_id,
        started_at=start_utc,
        ended_at=stop_utc,
        break_minutes=effective_break,
        entry_kind=resolved_kind,
    )
    await db.delete(clock)
    await db.flush()
    return entry
