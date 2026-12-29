"""Consultancy capacity planning (weekly resource allocations and utilization matrix).

Extracted from :mod:`myntos.domain.vaktplan.service` to keep both modules compact
while preserving every public symbol re-exported by ``service.py``.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT
from myntos.domain.lonn.errors import EmployeeNotFoundError
from myntos.domain.lonn.models import Employee, Employment
from myntos.domain.timer.errors import ProjectNotFoundError
from myntos.domain.timer.models import EmployeeTimeSettings, Project
from myntos.domain.vaktplan.errors import (
    InvalidVaktplanDataError,
    ResourceAllocationNotFoundError,
)
from myntos.domain.vaktplan.models import ResourceAllocation

HOURS_STEP = Decimal("0.01")
HOURS_ZERO = Decimal("0.00")
DEFAULT_WEEKLY_CAPACITY = Decimal("37.50")
HUNDRED = Decimal("100")
WORKDAYS_PER_WEEK = Decimal("5")
MIN_VALID_YEAR = 1900
MAX_VALID_YEAR = 2150
_MAX_PG_INT32 = 2_147_483_647


def _is_valid_pg_id(value: int) -> bool:
    """Return True if ``value`` is a valid PostgreSQL positive INT4 key."""
    return not isinstance(value, bool) and 1 <= value <= _MAX_PG_INT32


def _check_capacity_date(value: date, *, label: str = "dato") -> date:
    if value.year < MIN_VALID_YEAR or value.year > MAX_VALID_YEAR:
        raise InvalidVaktplanDataError(
            f"{label} må ligge mellom år {MIN_VALID_YEAR} og {MAX_VALID_YEAR}"
        )
    return value


def _weekly_capacity_for_week(emp: Employee, week_start: date) -> Decimal:
    """Compute contracted capacity hours for ``emp`` during the ISO week starting ``week_start``.

    Evaluates active employments workday-by-workday (Mon..Fri) so genuinely
    concurrent employments sum cleanly, future/ended employments outside the
    week contribute zero, and mid-week role transitions (e.g. ending Wed and
    restarting Thu) are never double-counted.
    """
    if not emp.employments:
        return DEFAULT_WEEKLY_CAPACITY

    workday_total = HOURS_ZERO
    had_workday_employment = False
    for offset in range(5):
        day = week_start + timedelta(days=offset)
        day_emps: list[Employment] = [
            e
            for e in emp.employments
            if e.start_date <= day and (e.end_date is None or e.end_date >= day)
        ]
        if day_emps:
            had_workday_employment = True
            day_weekly_equiv = sum(
                ((e.hours_per_week * e.fte_percent / HUNDRED) for e in day_emps),
                HOURS_ZERO,
            )
            workday_total += day_weekly_equiv / WORKDAYS_PER_WEEK

    if had_workday_employment:
        quantized = workday_total.quantize(HOURS_STEP, rounding=ROUND_HALF_UP)
        return quantized if quantized > HOURS_ZERO else DEFAULT_WEEKLY_CAPACITY

    # Edge case: an employment active strictly on Sat/Sun of this week.
    weekend_days = (week_start + timedelta(days=5), week_start + timedelta(days=6))
    weekend_totals: list[Decimal] = []
    for day in weekend_days:
        day_emps = [
            e
            for e in emp.employments
            if e.start_date <= day and (e.end_date is None or e.end_date >= day)
        ]
        if day_emps:
            weekend_totals.append(
                sum(
                    ((e.hours_per_week * e.fte_percent / HUNDRED) for e in day_emps),
                    HOURS_ZERO,
                )
            )
    if weekend_totals:
        avg_wknd = (sum(weekend_totals, HOURS_ZERO) / Decimal(len(weekend_totals))).quantize(
            HOURS_STEP, rounding=ROUND_HALF_UP
        )
        return avg_wknd if avg_wknd > HOURS_ZERO else DEFAULT_WEEKLY_CAPACITY

    return HOURS_ZERO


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


def _monday_of_week(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _check_allocation_hours(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidVaktplanDataError("Allokerte timer må være et gyldig timetall")
    if abs(value.adjusted()) > MAX_DECIMAL_EXPONENT:
        raise InvalidVaktplanDataError("Allokerte timer må være et gyldig timetall")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise InvalidVaktplanDataError("Allokerte timer kan ha maks to desimaler")
    max_hours = Decimal("168.00")
    if value <= HOURS_ZERO or value > max_hours:
        raise InvalidVaktplanDataError(f"Allokerte timer må være større enn 0 og maks {max_hours}")
    quantized = value.quantize(HOURS_STEP, rounding=ROUND_HALF_UP)
    if quantized <= HOURS_ZERO or quantized > max_hours:
        raise InvalidVaktplanDataError(f"Allokerte timer må være større enn 0 og maks {max_hours}")
    return quantized


def _clean_notes(value: str | None) -> str | None:
    if value is None:
        return None
    if "\x00" in value:
        raise InvalidVaktplanDataError("feltet inneholder ugyldige tegn")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > 500:
        raise InvalidVaktplanDataError("teksten kan være maks 500 tegn")
    return cleaned


async def _load_employee(db: AsyncSession, *, company: Company, employee_id: int) -> Employee:
    if not _is_valid_pg_id(employee_id):
        raise EmployeeNotFoundError("finner ikke den ansatte")
    emp = await db.scalar(
        select(Employee).where(Employee.id == employee_id, Employee.company_id == company.id)
    )
    if emp is None:
        raise EmployeeNotFoundError("finner ikke den ansatte")
    return emp


async def _load_project(db: AsyncSession, *, company: Company, project_id: int) -> Project:
    if not _is_valid_pg_id(project_id):
        raise ProjectNotFoundError("finner ikke prosjektet")
    proj = await db.scalar(
        select(Project).where(Project.id == project_id, Project.company_id == company.id)
    )
    if proj is None:
        raise ProjectNotFoundError("finner ikke prosjektet")
    return proj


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
    _check_capacity_date(week_start, label="ukestart")
    if week_start.weekday() != 0:
        raise InvalidVaktplanDataError(
            "ukestart (week_start) må være en mandag (starten på ISO-uken)"
        )
    employee = await _load_employee(db, company=company, employee_id=employee_id)
    project = await _load_project(db, company=company, project_id=project_id)
    hours = _check_allocation_hours(allocated_hours)
    cleaned_notes = _clean_notes(notes)

    stmt = (
        select(ResourceAllocation)
        .where(
            ResourceAllocation.company_id == company.id,
            ResourceAllocation.employee_id == employee.id,
            ResourceAllocation.project_id == project.id,
            ResourceAllocation.week_start == week_start,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    existing = await db.scalar(stmt)
    if existing is None:
        candidate = ResourceAllocation(
            company_id=company.id,
            employee_id=employee.id,
            project_id=project.id,
            week_start=week_start,
            allocated_hours=hours,
            notes=cleaned_notes,
            created_by_user_id=created_by_user_id,
        )
        try:
            async with db.begin_nested():
                db.add(candidate)
                await db.flush()
            existing = candidate
        except IntegrityError:
            existing = await db.scalar(stmt)
            if existing is None:  # pragma: no cover - defensive
                raise
            existing.allocated_hours = hours
            existing.notes = cleaned_notes
            await db.flush()
    else:
        existing.allocated_hours = hours
        existing.notes = cleaned_notes
        await db.flush()
    existing.employee = employee
    existing.project = project
    return existing


async def delete_allocation(db: AsyncSession, *, company: Company, allocation_id: int) -> None:
    """Delete a resource allocation strictly scoped to ``company``."""
    if not _is_valid_pg_id(allocation_id):
        raise ResourceAllocationNotFoundError("finner ikke ressursallokeringen")
    alloc = await db.scalar(
        select(ResourceAllocation)
        .where(ResourceAllocation.id == allocation_id, ResourceAllocation.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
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
    _check_capacity_date(start_week_date, label="fra_uke")
    if not 1 <= weeks <= 16:
        raise InvalidVaktplanDataError("antall uker i kapasitetsoversikten må være mellom 1 og 16")
    start_monday = _monday_of_week(start_week_date)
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
        fixed_weekly_cap: Decimal | None = (
            ts.normal_hours_per_week.quantize(HOURS_STEP, rounding=ROUND_HALF_UP)
            if ts is not None and ts.normal_hours_per_week > HOURS_ZERO
            else None
        )

        cells: list[CapacityWeekCell] = []
        emp_alloc_total = HOURS_ZERO
        emp_cap_total = HOURS_ZERO
        emp_overbooked = False

        for wk in week_starts:
            wk_cap = (
                fixed_weekly_cap
                if fixed_weekly_cap is not None
                else _weekly_capacity_for_week(emp, wk)
            )
            wk_allocs = alloc_by_emp_week[(emp.id, wk)]
            allocated = sum((a.allocated_hours for a in wk_allocs), HOURS_ZERO).quantize(
                HOURS_STEP, rounding=ROUND_HALF_UP
            )
            available = (wk_cap - allocated).quantize(HOURS_STEP, rounding=ROUND_HALF_UP)
            util_pct = (
                (allocated * HUNDRED / wk_cap).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
                if wk_cap > HOURS_ZERO
                else Decimal("0.0")
            )
            overbooked = allocated > wk_cap
            if overbooked:
                overbooked_cells += 1
                emp_overbooked = True
            emp_alloc_total = (emp_alloc_total + allocated).quantize(
                HOURS_STEP, rounding=ROUND_HALF_UP
            )
            emp_cap_total = (emp_cap_total + wk_cap).quantize(HOURS_STEP, rounding=ROUND_HALF_UP)
            cells.append(
                CapacityWeekCell(
                    week_start=wk,
                    iso_week=wk.isocalendar().week,
                    capacity_hours=wk_cap,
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

        row_normal_weekly = (
            fixed_weekly_cap
            if fixed_weekly_cap is not None
            else (emp_cap_total / Decimal(len(week_starts))).quantize(
                HOURS_STEP, rounding=ROUND_HALF_UP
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
                normal_hours_per_week=row_normal_weekly,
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
