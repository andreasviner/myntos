"""Domain service for shift scheduling (vaktplan) and consultancy capacity planning.

Nothing here commits; the HTTP request owns the database transaction so shift
swap approvals atomically update both :class:`ShiftSwapRequest` and
:class:`WorkShift`.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.ledger.dimensions import DimensionNotFoundError
from myntos.domain.ledger.models import Company, DimensionType, DimensionValue
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn.errors import EmployeeNotFoundError
from myntos.domain.lonn.models import Employee, Employment
from myntos.domain.timer.errors import ProjectNotFoundError
from myntos.domain.timer.models import EmployeeTimeSettings, Project
from myntos.domain.vaktplan.errors import (
    InvalidVaktplanDataError,
    ResourceAllocationNotFoundError,
    ShiftStateError,
    ShiftSwapNotFoundError,
    WorkShiftNotFoundError,
)
from myntos.domain.vaktplan.models import (
    VALID_SHIFT_STATUSES,
    VALID_SWAP_STATUSES,
    ResourceAllocation,
    ShiftSwapRequest,
    ShiftSwapStatus,
    WorkShift,
    WorkShiftStatus,
)


class _UnsetType:
    pass


UNSET: Final[_UnsetType] = _UnsetType()

_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
HOURS_STEP = Decimal("0.01")
HOURS_ZERO = Decimal("0.00")
DEFAULT_WEEKLY_CAPACITY = Decimal("37.50")
HUNDRED = Decimal("100")


# --- Value objects -------------------------------------------------------------------


@dataclass(frozen=True)
class DayRosterSummary:
    """Shift totals for one calendar day in a weekly roster."""

    day_date: date
    shift_count: int
    open_shift_count: int
    planned_hours: Decimal
    estimated_cost_nok: Decimal


@dataclass(frozen=True)
class WeeklyRoster:
    """Monday-to-Sunday shift schedule with staffing cost totals."""

    company_id: int
    week_start: date
    week_end: date
    iso_year: int
    iso_week: int
    shifts: list[WorkShift]
    days: list[DayRosterSummary]
    total_shifts: int
    open_shifts_count: int
    draft_shifts_count: int
    total_planned_hours: Decimal
    total_estimated_cost_nok: Decimal


@dataclass(frozen=True)
class AllocationEntryView:
    """One project allocation inside a consultant's weekly capacity cell."""

    id: int
    project_id: int
    project_code: str
    project_name: str
    allocated_hours: Decimal
    notes: str | None


@dataclass(frozen=True)
class CapacityWeekCell:
    """Weekly utilization cell for one employee and one ISO week."""

    week_start: date
    iso_week: int
    capacity_hours: Decimal
    allocated_hours: Decimal
    available_hours: Decimal
    utilization_percent: Decimal
    overbooked: bool
    allocations: list[AllocationEntryView]


@dataclass(frozen=True)
class EmployeeCapacityRow:
    """One active employee's capacity row across the requested weeks."""

    employee_id: int
    employee_name: str
    normal_hours_per_week: Decimal
    weeks: list[CapacityWeekCell]
    total_allocated_hours: Decimal
    total_capacity_hours: Decimal
    average_utilization_percent: Decimal
    has_overbooking: bool


@dataclass(frozen=True)
class CapacityMatrix:
    """Consultancy capacity planning matrix across multiple ISO weeks."""

    company_id: int
    start_week: date
    weeks: list[date]
    rows: list[EmployeeCapacityRow]
    overbooked_cells_count: int
    total_allocated_hours: Decimal
    total_capacity_hours: Decimal
    overall_utilization_percent: Decimal


# --- Pure helpers --------------------------------------------------------------------


def monday_of_week(day: date) -> date:
    """Snap any date to the Monday of its ISO week."""
    return day - timedelta(days=day.weekday())


def parse_hhmm(value: str, *, field: str) -> tuple[str, int]:
    """Validate ``HH:MM`` string and return ``(cleaned, minutes_since_midnight)``."""
    cleaned = value.strip()
    match = _HHMM_RE.match(cleaned)
    if match is None:
        raise InvalidVaktplanDataError(f"{field} må oppgis på formatet HH:MM (00:00-23:59)")
    hours = int(match.group(1))
    minutes = int(match.group(2))
    return cleaned, hours * 60 + minutes


def compute_planned_hours(start_time: str, end_time: str, break_minutes: int) -> Decimal:
    """Compute exact Decimal net shift hours from start/end ``HH:MM`` and break minutes.

    Supports overnight shifts where ``end_time <= start_time`` (rolls over
    midnight up to 24 hours).
    """
    _, start_min = parse_hhmm(start_time, field="Starttid")
    _, end_min = parse_hhmm(end_time, field="Sluttid")
    if break_minutes < 0 or break_minutes > 480:
        raise InvalidVaktplanDataError("pause må være mellom 0 og 480 minutter")
    gross_min = end_min - start_min
    if gross_min <= 0:
        gross_min += 24 * 60
    net_min = gross_min - break_minutes
    if net_min <= 0:
        raise InvalidVaktplanDataError("pausen kan ikke være lengre enn eller lik hele vakten")
    if net_min > 24 * 60:
        raise InvalidVaktplanDataError("en vakt kan ikke overstige 24 timer")
    return (Decimal(net_min) / Decimal("60")).quantize(HOURS_STEP, rounding=ROUND_HALF_UP)


def shift_estimated_cost(planned_hours: Decimal, hourly_cost_estimate: Decimal) -> Decimal:
    """Compute exact Decimal NOK staffing cost estimate for one shift."""
    return quantize_money(planned_hours * hourly_cost_estimate)


def _check_hours(value: Decimal, *, field: str, max_hours: Decimal) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidVaktplanDataError(f"{field} må være et gyldig timetall")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise InvalidVaktplanDataError(f"{field} kan ha maks to desimaler")
    quantized = value.quantize(HOURS_STEP, rounding=ROUND_HALF_UP)
    if quantized <= HOURS_ZERO or quantized > max_hours:
        raise InvalidVaktplanDataError(f"{field} må være større enn 0 og maks {max_hours}")
    return quantized


def _check_money(value: Decimal, *, field: str) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidVaktplanDataError(f"{field} må være et gyldig beløp")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise InvalidVaktplanDataError(f"{field} kan ha maks to desimaler (øre)")
    quantized = quantize_money(value)
    if quantized < ZERO:
        raise InvalidVaktplanDataError(f"{field} kan ikke være negativt")
    return quantized


def _clean_text(value: str | None, *, max_len: int) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len:
        raise InvalidVaktplanDataError(f"teksten kan være maks {max_len} tegn")
    return cleaned


# --- Internal company-scoped lookups -------------------------------------------------


async def _get_employee(db: AsyncSession, *, company: Company, employee_id: int) -> Employee:
    emp = await db.scalar(
        select(Employee).where(Employee.id == employee_id, Employee.company_id == company.id)
    )
    if emp is None:
        raise EmployeeNotFoundError("finner ikke den ansatte")
    return emp


async def _get_dimension_value(
    db: AsyncSession, *, company: Company, dimension_value_id: int
) -> DimensionValue:
    dim_val = await db.scalar(
        select(DimensionValue)
        .join(DimensionType, DimensionType.id == DimensionValue.dimension_type_id)
        .options(selectinload(DimensionValue.dimension_type))
        .where(DimensionValue.id == dimension_value_id, DimensionType.company_id == company.id)
    )
    if dim_val is None:
        raise DimensionNotFoundError("finner ikke avdelings- eller prosjektverdien")
    return dim_val


async def _get_project(db: AsyncSession, *, company: Company, project_id: int) -> Project:
    proj = await db.scalar(
        select(Project).where(Project.id == project_id, Project.company_id == company.id)
    )
    if proj is None:
        raise ProjectNotFoundError("finner ikke prosjektet")
    return proj


async def _get_shift(db: AsyncSession, *, company: Company, shift_id: int) -> WorkShift:
    shift = await db.scalar(
        select(WorkShift)
        .options(
            selectinload(WorkShift.employee),
            selectinload(WorkShift.dimension_value).selectinload(DimensionValue.dimension_type),
        )
        .where(WorkShift.id == shift_id, WorkShift.company_id == company.id)
    )
    if shift is None:
        raise WorkShiftNotFoundError("finner ikke vakten")
    return shift


async def _get_swap(db: AsyncSession, *, company: Company, swap_id: int) -> ShiftSwapRequest:
    swap = await db.scalar(
        select(ShiftSwapRequest)
        .options(
            selectinload(ShiftSwapRequest.shift).selectinload(WorkShift.employee),
            selectinload(ShiftSwapRequest.from_employee),
            selectinload(ShiftSwapRequest.to_employee),
        )
        .where(ShiftSwapRequest.id == swap_id, ShiftSwapRequest.company_id == company.id)
    )
    if swap is None:
        raise ShiftSwapNotFoundError("finner ikke forespørselen om vaktbytte")
    return swap


async def _default_hourly_cost(db: AsyncSession, *, company: Company, employee_id: int) -> Decimal:
    settings = await db.scalar(
        select(EmployeeTimeSettings).where(
            EmployeeTimeSettings.company_id == company.id,
            EmployeeTimeSettings.employee_id == employee_id,
        )
    )
    if settings is not None:
        if settings.hourly_wage_rate is not None and settings.hourly_wage_rate > ZERO:
            return settings.hourly_wage_rate
        if settings.internal_cost_rate > ZERO:
            return settings.internal_cost_rate
    return ZERO


# --- Shifts & Weekly Roster ----------------------------------------------------------


async def get_weekly_roster(
    db: AsyncSession,
    *,
    company: Company,
    week_date: date,
    employee_id: int | None = None,
    dimension_value_id: int | None = None,
) -> WeeklyRoster:
    """Return the Monday-Sunday shift schedule and estimated staffing cost for a week."""
    start = monday_of_week(week_date)
    end = start + timedelta(days=6)
    iso = start.isocalendar()

    query = (
        select(WorkShift)
        .options(
            selectinload(WorkShift.employee),
            selectinload(WorkShift.dimension_value).selectinload(DimensionValue.dimension_type),
        )
        .where(
            WorkShift.company_id == company.id,
            WorkShift.shift_date >= start,
            WorkShift.shift_date <= end,
        )
    )
    if employee_id is not None:
        query = query.where(WorkShift.employee_id == employee_id)
    if dimension_value_id is not None:
        query = query.where(WorkShift.dimension_value_id == dimension_value_id)

    shifts = list(
        await db.scalars(
            query.order_by(
                WorkShift.shift_date.asc(), WorkShift.start_time.asc(), WorkShift.id.asc()
            )
        )
    )

    by_day: dict[date, list[WorkShift]] = defaultdict(list)
    for sh in shifts:
        by_day[sh.shift_date].append(sh)

    days: list[DayRosterSummary] = []
    total_hours = HOURS_ZERO
    total_cost = ZERO
    open_count = 0
    draft_count = 0
    active_shift_count = 0

    for offset in range(7):
        day = start + timedelta(days=offset)
        day_shifts = by_day[day]
        active = [s for s in day_shifts if s.status != WorkShiftStatus.AVLYST.value]
        d_hours = sum((s.planned_hours for s in active), HOURS_ZERO).quantize(
            HOURS_STEP, rounding=ROUND_HALF_UP
        )
        d_cost = quantize_money(
            sum(
                (shift_estimated_cost(s.planned_hours, s.hourly_cost_estimate) for s in active),
                ZERO,
            )
        )
        d_open = sum(1 for s in active if s.employee_id is None)
        days.append(
            DayRosterSummary(
                day_date=day,
                shift_count=len(active),
                open_shift_count=d_open,
                planned_hours=d_hours,
                estimated_cost_nok=d_cost,
            )
        )
        active_shift_count += len(active)
        open_count += d_open
        draft_count += sum(1 for s in active if s.status == WorkShiftStatus.UTKAST.value)
        total_hours = (total_hours + d_hours).quantize(HOURS_STEP, rounding=ROUND_HALF_UP)
        total_cost = quantize_money(total_cost + d_cost)

    return WeeklyRoster(
        company_id=company.id,
        week_start=start,
        week_end=end,
        iso_year=iso.year,
        iso_week=iso.week,
        shifts=shifts,
        days=days,
        total_shifts=active_shift_count,
        open_shifts_count=open_count,
        draft_shifts_count=draft_count,
        total_planned_hours=total_hours,
        total_estimated_cost_nok=total_cost,
    )


async def create_shift(
    db: AsyncSession,
    *,
    company: Company,
    shift_date: date,
    start_time: str,
    end_time: str,
    role_label: str,
    employee_id: int | None = None,
    dimension_value_id: int | None = None,
    break_minutes: int = 30,
    planned_hours: Decimal | None = None,
    hourly_cost_estimate: Decimal | None = None,
    status_value: str = WorkShiftStatus.UTKAST.value,
    notes: str | None = None,
    created_by_user_id: int | None = None,
) -> WorkShift:
    """Create a scheduled or open (unassigned) shift in ``company``."""
    cleaned_role = role_label.strip()
    if not cleaned_role:
        raise InvalidVaktplanDataError("rolle eller vaktbetegnelse må oppgis")
    if status_value not in VALID_SHIFT_STATUSES:
        raise InvalidVaktplanDataError(f"ukjent vaktstatus {status_value!r}")

    cleaned_start, _ = parse_hhmm(start_time, field="Starttid")
    cleaned_end, _ = parse_hhmm(end_time, field="Sluttid")
    computed_hours = compute_planned_hours(cleaned_start, cleaned_end, break_minutes)
    final_hours = (
        _check_hours(planned_hours, field="Planlagte timer", max_hours=Decimal("24.00"))
        if planned_hours is not None
        else computed_hours
    )

    employee: Employee | None = None
    if employee_id is not None:
        employee = await _get_employee(db, company=company, employee_id=employee_id)

    dim_val: DimensionValue | None = None
    if dimension_value_id is not None:
        dim_val = await _get_dimension_value(
            db, company=company, dimension_value_id=dimension_value_id
        )

    if hourly_cost_estimate is not None:
        cost = _check_money(hourly_cost_estimate, field="Estimert timekostnad")
    elif employee is not None:
        cost = await _default_hourly_cost(db, company=company, employee_id=employee.id)
    else:
        cost = ZERO

    shift = WorkShift(
        company_id=company.id,
        employee_id=employee.id if employee is not None else None,
        dimension_value_id=dim_val.id if dim_val is not None else None,
        shift_date=shift_date,
        start_time=cleaned_start,
        end_time=cleaned_end,
        break_minutes=break_minutes,
        planned_hours=final_hours,
        role_label=cleaned_role[:80],
        hourly_cost_estimate=cost,
        status=status_value,
        notes=_clean_text(notes, max_len=500),
        created_by_user_id=created_by_user_id,
    )
    db.add(shift)
    await db.flush()
    shift.employee = employee
    shift.dimension_value = dim_val
    return shift


async def update_shift(
    db: AsyncSession,
    *,
    company: Company,
    shift_id: int,
    employee_id: int | None | _UnsetType = UNSET,
    dimension_value_id: int | None | _UnsetType = UNSET,
    shift_date: date | _UnsetType = UNSET,
    start_time: str | _UnsetType = UNSET,
    end_time: str | _UnsetType = UNSET,
    break_minutes: int | _UnsetType = UNSET,
    planned_hours: Decimal | _UnsetType = UNSET,
    role_label: str | _UnsetType = UNSET,
    hourly_cost_estimate: Decimal | _UnsetType = UNSET,
    status_value: str | _UnsetType = UNSET,
    notes: str | None | _UnsetType = UNSET,
) -> WorkShift:
    """Update fields on an existing work shift."""
    shift = await _get_shift(db, company=company, shift_id=shift_id)

    if not isinstance(employee_id, _UnsetType):
        if employee_id is None:
            shift.employee_id = None
            shift.employee = None
        else:
            emp = await _get_employee(db, company=company, employee_id=employee_id)
            shift.employee_id = emp.id
            shift.employee = emp

    if not isinstance(dimension_value_id, _UnsetType):
        if dimension_value_id is None:
            shift.dimension_value_id = None
            shift.dimension_value = None
        else:
            dv = await _get_dimension_value(
                db, company=company, dimension_value_id=dimension_value_id
            )
            shift.dimension_value_id = dv.id
            shift.dimension_value = dv

    if not isinstance(shift_date, _UnsetType):
        shift.shift_date = shift_date

    time_changed = False
    if not isinstance(start_time, _UnsetType):
        shift.start_time, _ = parse_hhmm(start_time, field="Starttid")
        time_changed = True
    if not isinstance(end_time, _UnsetType):
        shift.end_time, _ = parse_hhmm(end_time, field="Sluttid")
        time_changed = True
    if not isinstance(break_minutes, _UnsetType):
        if break_minutes < 0 or break_minutes > 480:
            raise InvalidVaktplanDataError("pause må være mellom 0 og 480 minutter")
        shift.break_minutes = break_minutes
        time_changed = True

    if not isinstance(planned_hours, _UnsetType):
        shift.planned_hours = _check_hours(
            planned_hours, field="Planlagte timer", max_hours=Decimal("24.00")
        )
    elif time_changed:
        shift.planned_hours = compute_planned_hours(
            shift.start_time, shift.end_time, shift.break_minutes
        )

    if not isinstance(role_label, _UnsetType):
        cleaned = role_label.strip()
        if not cleaned:
            raise InvalidVaktplanDataError("rolle eller vaktbetegnelse må oppgis")
        shift.role_label = cleaned[:80]
    if not isinstance(hourly_cost_estimate, _UnsetType):
        shift.hourly_cost_estimate = _check_money(
            hourly_cost_estimate, field="Estimert timekostnad"
        )
    if not isinstance(status_value, _UnsetType):
        if status_value not in VALID_SHIFT_STATUSES:
            raise InvalidVaktplanDataError(f"ukjent vaktstatus {status_value!r}")
        shift.status = status_value
    if not isinstance(notes, _UnsetType):
        shift.notes = _clean_text(notes, max_len=500)

    await db.flush()
    return shift


async def delete_shift(db: AsyncSession, *, company: Company, shift_id: int) -> None:
    """Delete a work shift from ``company``."""
    shift = await _get_shift(db, company=company, shift_id=shift_id)
    await db.delete(shift)
    await db.flush()


async def publish_shifts(
    db: AsyncSession,
    *,
    company: Company,
    week_start: date | None = None,
    shift_ids: Sequence[int] | None = None,
) -> list[WorkShift]:
    """Publish draft shifts (``utkast`` -> ``publisert``) for a week or explicit shift ids."""
    if week_start is None and not shift_ids:
        raise InvalidVaktplanDataError("oppgi enten uke (week_start) eller spesifikke vakt-ID-er")

    query = (
        select(WorkShift)
        .options(
            selectinload(WorkShift.employee),
            selectinload(WorkShift.dimension_value).selectinload(DimensionValue.dimension_type),
        )
        .where(
            WorkShift.company_id == company.id,
            WorkShift.status == WorkShiftStatus.UTKAST.value,
        )
    )
    if week_start is not None:
        monday = monday_of_week(week_start)
        sunday = monday + timedelta(days=6)
        query = query.where(WorkShift.shift_date >= monday, WorkShift.shift_date <= sunday)
    if shift_ids:
        query = query.where(WorkShift.id.in_(list(shift_ids)))

    shifts = list(await db.scalars(query.order_by(WorkShift.shift_date, WorkShift.start_time)))
    for sh in shifts:
        sh.status = WorkShiftStatus.PUBLISERT.value
    await db.flush()
    return shifts


# --- Shift Swap Requests (Vaktbytte) -------------------------------------------------


async def list_swap_requests(
    db: AsyncSession, *, company: Company, status_filter: str | None = None
) -> list[ShiftSwapRequest]:
    """List shift swap requests for ``company``."""
    query = (
        select(ShiftSwapRequest)
        .options(
            selectinload(ShiftSwapRequest.shift).selectinload(WorkShift.employee),
            selectinload(ShiftSwapRequest.from_employee),
            selectinload(ShiftSwapRequest.to_employee),
        )
        .where(ShiftSwapRequest.company_id == company.id)
    )
    if status_filter is not None:
        if status_filter not in VALID_SWAP_STATUSES:
            raise InvalidVaktplanDataError(f"ukjent byttestatus {status_filter!r}")
        query = query.where(ShiftSwapRequest.status == status_filter)
    rows = await db.scalars(
        query.order_by(ShiftSwapRequest.created_at.desc(), ShiftSwapRequest.id.desc())
    )
    return list(rows)


async def create_swap_request(
    db: AsyncSession,
    *,
    company: Company,
    shift_id: int,
    from_employee_id: int,
    to_employee_id: int | None = None,
    reason: str | None = None,
) -> ShiftSwapRequest:
    """Create a pending shift swap request and mark the shift ``bytte_onsket``."""
    shift = await _get_shift(db, company=company, shift_id=shift_id)
    if shift.status == WorkShiftStatus.AVLYST.value:
        raise ShiftStateError("kan ikke be om bytte på en avlyst vakt")
    from_emp = await _get_employee(db, company=company, employee_id=from_employee_id)
    if shift.employee_id != from_emp.id:
        raise InvalidVaktplanDataError(
            "kan bare be om vaktbytte for den ansatte som faktisk er satt opp på vakten"
        )
    to_emp: Employee | None = None
    if to_employee_id is not None:
        if to_employee_id == from_emp.id:
            raise InvalidVaktplanDataError("kan ikke bytte vakt med den samme ansatte")
        to_emp = await _get_employee(db, company=company, employee_id=to_employee_id)

    pending_exists = await db.scalar(
        select(ShiftSwapRequest.id).where(
            ShiftSwapRequest.company_id == company.id,
            ShiftSwapRequest.shift_id == shift.id,
            ShiftSwapRequest.status == ShiftSwapStatus.VENTER.value,
        )
    )
    if pending_exists is not None:
        raise ShiftStateError("det finnes allerede en ventende bytteforespørsel for denne vakten")

    swap = ShiftSwapRequest(
        company_id=company.id,
        shift_id=shift.id,
        from_employee_id=from_emp.id,
        to_employee_id=to_emp.id if to_emp is not None else None,
        status=ShiftSwapStatus.VENTER.value,
        reason=_clean_text(reason, max_len=500),
    )
    shift.status = WorkShiftStatus.BYTTE_ONSKET.value
    db.add(swap)
    await db.flush()
    swap.shift = shift
    swap.from_employee = from_emp
    swap.to_employee = to_emp
    return swap


async def decide_swap_request(
    db: AsyncSession,
    *,
    company: Company,
    swap_id: int,
    approve: bool,
    to_employee_id: int | None = None,
    decided_by_user_id: int | None = None,
) -> ShiftSwapRequest:
    """Approve or reject a pending shift swap, updating ``WorkShift.employee_id`` atomically."""
    swap = await _get_swap(db, company=company, swap_id=swap_id)
    if swap.status != ShiftSwapStatus.VENTER.value:
        raise ShiftStateError("denne bytteforespørselen er allerede behandlet")
    if (
        approve
        and decided_by_user_id is not None
        and swap.from_employee is not None
        and swap.from_employee.user_id == decided_by_user_id
    ):
        from myntos.domain.identity.access import Permission, has_permission
        from myntos.domain.identity.errors import PermissionDeniedError
        from myntos.domain.identity.models import CompanyMembership, User

        other_managers = list(
            await db.scalars(
                select(CompanyMembership)
                .join(User, User.id == CompanyMembership.user_id)
                .where(
                    CompanyMembership.company_id == company.id,
                    CompanyMembership.user_id != decided_by_user_id,
                    User.is_active.is_(True),
                    User.deleted_at.is_(None),
                )
            )
        )
        if any(has_permission(m.role, Permission.LEDGER_CLOSE) for m in other_managers):
            raise PermissionDeniedError(
                "du kan ikke godkjenne ditt eget vaktbytte når selskapet har en annen leder"
            )

    now = utc_now()
    if approve:
        final_to_emp = swap.to_employee
        if to_employee_id is not None:
            if to_employee_id == swap.from_employee_id:
                raise InvalidVaktplanDataError("overtakende ansatt kan ikke være den samme ansatte")
            final_to_emp = await _get_employee(db, company=company, employee_id=to_employee_id)
            swap.to_employee_id = final_to_emp.id
            swap.to_employee = final_to_emp

        swap.status = ShiftSwapStatus.GODKJENT.value
        swap.decided_by_user_id = decided_by_user_id
        swap.decided_at = now
        # Atomically reassign the shift (or leave open if no replacement chosen) and publish.
        swap.shift.employee_id = final_to_emp.id if final_to_emp is not None else None
        swap.shift.employee = final_to_emp
        if swap.shift.status != WorkShiftStatus.AVLYST.value:
            swap.shift.status = WorkShiftStatus.PUBLISERT.value
    else:
        swap.status = ShiftSwapStatus.AVSLATT.value
        swap.decided_by_user_id = decided_by_user_id
        swap.decided_at = now
        if swap.shift.status == WorkShiftStatus.BYTTE_ONSKET.value:
            swap.shift.status = WorkShiftStatus.PUBLISERT.value

    await db.flush()
    return swap


# --- Consultancy Capacity Planning (ResourceAllocation) ------------------------------


async def upsert_allocation(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    project_id: int,
    week_start: date,
    allocated_hours: Decimal,
    notes: str | None = None,
    created_by_user_id: int | None = None,
) -> ResourceAllocation:
    """Create or update a weekly consultant-to-project hour allocation."""
    if week_start.weekday() != 0:
        raise InvalidVaktplanDataError(
            "ukestart (week_start) må være en mandag (starten på ISO-uken)"
        )
    employee = await _get_employee(db, company=company, employee_id=employee_id)
    project = await _get_project(db, company=company, project_id=project_id)
    hours = _check_hours(allocated_hours, field="Allokerte timer", max_hours=Decimal("168.00"))
    cleaned_notes = _clean_text(notes, max_len=500)

    existing = await db.scalar(
        select(ResourceAllocation).where(
            ResourceAllocation.company_id == company.id,
            ResourceAllocation.employee_id == employee.id,
            ResourceAllocation.project_id == project.id,
            ResourceAllocation.week_start == week_start,
        )
    )
    if existing is None:
        existing = ResourceAllocation(
            company_id=company.id,
            employee_id=employee.id,
            project_id=project.id,
            week_start=week_start,
            allocated_hours=hours,
            notes=cleaned_notes,
            created_by_user_id=created_by_user_id,
        )
        db.add(existing)
    else:
        existing.allocated_hours = hours
        existing.notes = cleaned_notes
    await db.flush()
    existing.employee = employee
    existing.project = project
    return existing


async def delete_allocation(db: AsyncSession, *, company: Company, allocation_id: int) -> None:
    """Delete a resource allocation strictly scoped to ``company``."""
    alloc = await db.scalar(
        select(ResourceAllocation).where(
            ResourceAllocation.id == allocation_id, ResourceAllocation.company_id == company.id
        )
    )
    if alloc is None:
        raise ResourceAllocationNotFoundError("finner ikke ressursallokeringen")
    await db.delete(alloc)
    await db.flush()


async def get_capacity_matrix(
    db: AsyncSession,
    *,
    company: Company,
    start_week_date: date,
    weeks: int = 4,
) -> CapacityMatrix:
    """Build consultancy capacity utilization grid per employee across ``weeks`` ISO weeks."""
    if not 1 <= weeks <= 16:
        raise InvalidVaktplanDataError("antall uker i kapasitetsoversikten må være mellom 1 og 16")
    start_monday = monday_of_week(start_week_date)
    week_starts = [start_monday + timedelta(days=7 * i) for i in range(weeks)]
    end_monday = week_starts[-1]

    employees = list(
        await db.scalars(
            select(Employee)
            .options(selectinload(Employee.employments))
            .where(Employee.company_id == company.id, Employee.is_active.is_(True))
            .order_by(Employee.full_name, Employee.id)
        )
    )
    time_settings = {
        ts.employee_id: ts
        for ts in await db.scalars(
            select(EmployeeTimeSettings).where(EmployeeTimeSettings.company_id == company.id)
        )
    }

    allocations = list(
        await db.scalars(
            select(ResourceAllocation)
            .options(selectinload(ResourceAllocation.project))
            .where(
                ResourceAllocation.company_id == company.id,
                ResourceAllocation.week_start >= start_monday,
                ResourceAllocation.week_start <= end_monday,
            )
            .order_by(ResourceAllocation.week_start, ResourceAllocation.project_id)
        )
    )
    alloc_by_emp_week: dict[tuple[int, date], list[ResourceAllocation]] = defaultdict(list)
    for alloc in allocations:
        alloc_by_emp_week[(alloc.employee_id, alloc.week_start)].append(alloc)

    rows: list[EmployeeCapacityRow] = []
    overbooked_cells = 0
    grand_alloc = HOURS_ZERO
    grand_cap = HOURS_ZERO

    for emp in employees:
        ts = time_settings.get(emp.id)
        if ts is not None and ts.normal_hours_per_week > HOURS_ZERO:
            weekly_cap = ts.normal_hours_per_week.quantize(HOURS_STEP, rounding=ROUND_HALF_UP)
        else:
            active_emps: list[Employment] = [
                e for e in emp.employments if e.end_date is None or e.end_date >= start_monday
            ]
            if active_emps:
                emp_hours = sum(
                    ((e.hours_per_week * e.fte_percent / HUNDRED) for e in active_emps),
                    HOURS_ZERO,
                ).quantize(HOURS_STEP, rounding=ROUND_HALF_UP)
                weekly_cap = emp_hours if emp_hours > HOURS_ZERO else DEFAULT_WEEKLY_CAPACITY
            else:
                weekly_cap = DEFAULT_WEEKLY_CAPACITY

        cells: list[CapacityWeekCell] = []
        emp_alloc_total = HOURS_ZERO
        emp_cap_total = HOURS_ZERO
        emp_overbooked = False

        for wk in week_starts:
            wk_allocs = alloc_by_emp_week[(emp.id, wk)]
            allocated = sum((a.allocated_hours for a in wk_allocs), HOURS_ZERO).quantize(
                HOURS_STEP, rounding=ROUND_HALF_UP
            )
            available = (weekly_cap - allocated).quantize(HOURS_STEP, rounding=ROUND_HALF_UP)
            util_pct = (
                (allocated * HUNDRED / weekly_cap).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
                if weekly_cap > HOURS_ZERO
                else Decimal("0.0")
            )
            overbooked = allocated > weekly_cap
            if overbooked:
                overbooked_cells += 1
                emp_overbooked = True
            emp_alloc_total = (emp_alloc_total + allocated).quantize(
                HOURS_STEP, rounding=ROUND_HALF_UP
            )
            emp_cap_total = (emp_cap_total + weekly_cap).quantize(
                HOURS_STEP, rounding=ROUND_HALF_UP
            )
            cells.append(
                CapacityWeekCell(
                    week_start=wk,
                    iso_week=wk.isocalendar().week,
                    capacity_hours=weekly_cap,
                    allocated_hours=allocated,
                    available_hours=available,
                    utilization_percent=util_pct,
                    overbooked=overbooked,
                    allocations=[
                        AllocationEntryView(
                            id=a.id,
                            project_id=a.project_id,
                            project_code=a.project.code,
                            project_name=a.project.name,
                            allocated_hours=a.allocated_hours,
                            notes=a.notes,
                        )
                        for a in wk_allocs
                    ],
                )
            )

        avg_util = (
            (emp_alloc_total * HUNDRED / emp_cap_total).quantize(
                Decimal("0.1"), rounding=ROUND_HALF_UP
            )
            if emp_cap_total > HOURS_ZERO
            else Decimal("0.0")
        )
        rows.append(
            EmployeeCapacityRow(
                employee_id=emp.id,
                employee_name=emp.full_name,
                normal_hours_per_week=weekly_cap,
                weeks=cells,
                total_allocated_hours=emp_alloc_total,
                total_capacity_hours=emp_cap_total,
                average_utilization_percent=avg_util,
                has_overbooking=emp_overbooked,
            )
        )
        grand_alloc = (grand_alloc + emp_alloc_total).quantize(HOURS_STEP, rounding=ROUND_HALF_UP)
        grand_cap = (grand_cap + emp_cap_total).quantize(HOURS_STEP, rounding=ROUND_HALF_UP)

    overall_util = (
        (grand_alloc * HUNDRED / grand_cap).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        if grand_cap > HOURS_ZERO
        else Decimal("0.0")
    )
    return CapacityMatrix(
        company_id=company.id,
        start_week=start_monday,
        weeks=week_starts,
        rows=rows,
        overbooked_cells_count=overbooked_cells,
        total_allocated_hours=grand_alloc,
        total_capacity_hours=grand_cap,
        overall_utilization_percent=overall_util,
    )
