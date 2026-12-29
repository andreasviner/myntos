"""Shift scheduling (vaktplan) and consultancy capacity planning API endpoints.

Strictly company-scoped through :data:`CurrentCompany`. Covers weekly Mon-Sun
shift rosters with staffing cost estimates, open/unassigned shifts, bulk shift
publishing, employee shift swap approvals (updating ``WorkShift.employee_id``
atomically), and multi-week consultancy project capacity matrices with
overbooking detection (> 100 %). Posts nothing to the general ledger.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field

from myntos.api.deps import KEY_READ, CurrentCompany, CurrentUser, DbSession, key_write
from myntos.core.clock import as_utc, oslo_today
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.lonn._decimals import MAX_PAYROLL_AMOUNT
from myntos.domain.vaktplan import service as vaktplan_service
from myntos.domain.vaktplan.models import ResourceAllocation, ShiftSwapRequest, WorkShift

router = APIRouter(tags=["vaktplan"])

ShiftStatusLiteral = Literal["utkast", "publisert", "bytte_onsket", "avlyst"]
SwapStatusLiteral = Literal["venter", "godkjent", "avslatt"]


# --- Schemas -------------------------------------------------------------------------


class WorkShiftResponse(BaseModel):
    id: int
    company_id: int
    employee_id: int | None
    employee_name: str | None
    dimension_value_id: int | None
    dimension_label: str | None
    shift_date: date
    start_time: str
    end_time: str
    break_minutes: int
    planned_hours: Decimal
    role_label: str
    hourly_cost_estimate: Decimal
    estimated_cost_nok: Decimal
    status: str
    notes: str | None
    created_by_user_id: int | None
    created_at: datetime


class DayRosterSummaryResponse(BaseModel):
    day_date: date
    shift_count: int
    open_shift_count: int
    planned_hours: Decimal
    estimated_cost_nok: Decimal


class WeeklyRosterResponse(BaseModel):
    company_id: int
    week_start: date
    week_end: date
    iso_year: int
    iso_week: int
    shifts: list[WorkShiftResponse]
    days: list[DayRosterSummaryResponse]
    total_shifts: int
    open_shifts_count: int
    draft_shifts_count: int
    total_planned_hours: Decimal
    total_estimated_cost_nok: Decimal


class CreateWorkShiftRequest(BaseModel):
    employee_id: int | None = None
    dimension_value_id: int | None = None
    shift_date: date
    start_time: str = Field(min_length=5, max_length=5)
    end_time: str = Field(min_length=5, max_length=5)
    break_minutes: int = Field(default=30, ge=0, le=480)
    planned_hours: Decimal | None = Field(default=None, gt=0, le=24, allow_inf_nan=False)
    role_label: str = Field(min_length=1, max_length=80)
    hourly_cost_estimate: Decimal | None = Field(
        default=None, ge=0, le=MAX_PAYROLL_AMOUNT, allow_inf_nan=False
    )
    status: ShiftStatusLiteral = "utkast"
    notes: str | None = Field(default=None, max_length=500)


class UpdateWorkShiftRequest(BaseModel):
    employee_id: int | None = None
    dimension_value_id: int | None = None
    shift_date: date | None = None
    start_time: str | None = Field(default=None, min_length=5, max_length=5)
    end_time: str | None = Field(default=None, min_length=5, max_length=5)
    break_minutes: int | None = Field(default=None, ge=0, le=480)
    planned_hours: Decimal | None = Field(default=None, gt=0, le=24, allow_inf_nan=False)
    role_label: str | None = Field(default=None, min_length=1, max_length=80)
    hourly_cost_estimate: Decimal | None = Field(
        default=None, ge=0, le=MAX_PAYROLL_AMOUNT, allow_inf_nan=False
    )
    status: ShiftStatusLiteral | None = None
    notes: str | None = Field(default=None, max_length=500)


class PublishShiftsRequest(BaseModel):
    week_start: date | None = None
    shift_ids: list[int] | None = Field(default=None, max_length=500)


class PublishShiftsResponse(BaseModel):
    company_id: int
    published_count: int
    shifts: list[WorkShiftResponse]


class ShiftSwapResponse(BaseModel):
    id: int
    company_id: int
    shift_id: int
    shift_date: date
    shift_start_time: str
    shift_end_time: str
    shift_role_label: str
    from_employee_id: int
    from_employee_name: str
    to_employee_id: int | None
    to_employee_name: str | None
    status: str
    reason: str | None
    decided_by_user_id: int | None
    decided_at: datetime | None
    created_at: datetime


class CreateShiftSwapRequest(BaseModel):
    shift_id: int
    from_employee_id: int
    to_employee_id: int | None = None
    reason: str | None = Field(default=None, max_length=500)


class DecideShiftSwapRequest(BaseModel):
    approve: bool
    to_employee_id: int | None = None


class ResourceAllocationResponse(BaseModel):
    id: int
    company_id: int
    employee_id: int
    employee_name: str
    project_id: int
    project_code: str
    project_name: str
    week_start: date
    allocated_hours: Decimal
    notes: str | None
    created_at: datetime


class UpsertResourceAllocationRequest(BaseModel):
    employee_id: int
    project_id: int
    week_start: date
    allocated_hours: Decimal = Field(gt=0, le=168, allow_inf_nan=False)
    notes: str | None = Field(default=None, max_length=500)


class AllocationEntryResponse(BaseModel):
    id: int
    project_id: int
    project_code: str
    project_name: str
    allocated_hours: Decimal
    notes: str | None


class CapacityWeekCellResponse(BaseModel):
    week_start: date
    iso_week: int
    capacity_hours: Decimal
    allocated_hours: Decimal
    available_hours: Decimal
    utilization_percent: Decimal
    overbooked: bool
    allocations: list[AllocationEntryResponse]


class EmployeeCapacityRowResponse(BaseModel):
    employee_id: int
    employee_name: str
    normal_hours_per_week: Decimal
    weeks: list[CapacityWeekCellResponse]
    total_allocated_hours: Decimal
    total_capacity_hours: Decimal
    average_utilization_percent: Decimal
    has_overbooking: bool


class CapacityMatrixResponse(BaseModel):
    company_id: int
    start_week: date
    weeks: list[date]
    rows: list[EmployeeCapacityRowResponse]
    overbooked_cells_count: int
    total_allocated_hours: Decimal
    total_capacity_hours: Decimal
    overall_utilization_percent: Decimal


# --- Response mappers ----------------------------------------------------------------


def _shift_response(shift: WorkShift) -> WorkShiftResponse:
    dim_label: str | None = None
    if shift.dimension_value is not None:
        dim_type = shift.dimension_value.dimension_type
        dv = shift.dimension_value
        dim_label = f"{dim_type.code}: {dv.value} ({dv.description})"
    return WorkShiftResponse(
        id=shift.id,
        company_id=shift.company_id,
        employee_id=shift.employee_id,
        employee_name=shift.employee.full_name if shift.employee else None,
        dimension_value_id=shift.dimension_value_id,
        dimension_label=dim_label,
        shift_date=shift.shift_date,
        start_time=shift.start_time,
        end_time=shift.end_time,
        break_minutes=shift.break_minutes,
        planned_hours=shift.planned_hours,
        role_label=shift.role_label,
        hourly_cost_estimate=shift.hourly_cost_estimate,
        estimated_cost_nok=vaktplan_service.shift_estimated_cost(
            shift.planned_hours, shift.hourly_cost_estimate
        ),
        status=shift.status,
        notes=shift.notes,
        created_by_user_id=shift.created_by_user_id,
        created_at=as_utc(shift.created_at),
    )


def _swap_response(swap: ShiftSwapRequest) -> ShiftSwapResponse:
    return ShiftSwapResponse(
        id=swap.id,
        company_id=swap.company_id,
        shift_id=swap.shift_id,
        shift_date=swap.shift.shift_date,
        shift_start_time=swap.shift.start_time,
        shift_end_time=swap.shift.end_time,
        shift_role_label=swap.shift.role_label,
        from_employee_id=swap.from_employee_id,
        from_employee_name=swap.from_employee.full_name,
        to_employee_id=swap.to_employee_id,
        to_employee_name=swap.to_employee.full_name if swap.to_employee else None,
        status=swap.status,
        reason=swap.reason,
        decided_by_user_id=swap.decided_by_user_id,
        decided_at=as_utc(swap.decided_at) if swap.decided_at else None,
        created_at=as_utc(swap.created_at),
    )


def _allocation_response(alloc: ResourceAllocation) -> ResourceAllocationResponse:
    return ResourceAllocationResponse(
        id=alloc.id,
        company_id=alloc.company_id,
        employee_id=alloc.employee_id,
        employee_name=alloc.employee.full_name,
        project_id=alloc.project_id,
        project_code=alloc.project.code,
        project_name=alloc.project.name,
        week_start=alloc.week_start,
        allocated_hours=alloc.allocated_hours,
        notes=alloc.notes,
        created_at=as_utc(alloc.created_at),
    )


# --- Routes: Weekly Roster & Shifts --------------------------------------------------


@router.get(
    "/companies/{company_id}/vaktplan/uke",
    summary="Get Monday-Sunday shift roster and staffing cost estimate",
    openapi_extra=KEY_READ,
)
async def get_vaktplan_weekly_roster(
    context: CurrentCompany,
    db: DbSession,
    uke: Annotated[date | None, Query()] = None,
    employee_id: Annotated[int | None, Query()] = None,
    dimension_value_id: Annotated[int | None, Query()] = None,
) -> WeeklyRosterResponse:
    """Return the Monday-Sunday shift roster, per-day totals, and estimated NOK staffing cost.

    Pass any date in ``uke`` (defaults to today) and Myntos snaps it to the
    Monday of that ISO week. Cancelled shifts (``avlyst``) are excluded from
    hour and staffing cost totals. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    roster = await vaktplan_service.get_weekly_roster(
        db,
        company=context.company,
        week_date=uke or oslo_today(),
        employee_id=employee_id,
        dimension_value_id=dimension_value_id,
    )
    return WeeklyRosterResponse(
        company_id=roster.company_id,
        week_start=roster.week_start,
        week_end=roster.week_end,
        iso_year=roster.iso_year,
        iso_week=roster.iso_week,
        shifts=[_shift_response(sh) for sh in roster.shifts],
        days=[
            DayRosterSummaryResponse(
                day_date=d.day_date,
                shift_count=d.shift_count,
                open_shift_count=d.open_shift_count,
                planned_hours=d.planned_hours,
                estimated_cost_nok=d.estimated_cost_nok,
            )
            for d in roster.days
        ],
        total_shifts=roster.total_shifts,
        open_shifts_count=roster.open_shifts_count,
        draft_shifts_count=roster.draft_shifts_count,
        total_planned_hours=roster.total_planned_hours,
        total_estimated_cost_nok=roster.total_estimated_cost_nok,
    )


@router.post(
    "/companies/{company_id}/vaktplan/vakter",
    status_code=status.HTTP_201_CREATED,
    summary="Create a work shift",
    openapi_extra=key_write("opprette en vakt i vaktplanen"),
)
async def create_vaktplan_shift(
    payload: CreateWorkShiftRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> WorkShiftResponse:
    """Create a scheduled work shift (assigned to an employee or open when ``employee_id`` is null).

    Automatically calculates exact ``Decimal`` ``planned_hours`` from
    ``start_time``, ``end_time`` (supporting overnight shifts), and
    ``break_minutes`` when omitted. Defaults ``hourly_cost_estimate`` from the
    employee's time settings when not provided. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    shift = await vaktplan_service.create_shift(
        db,
        company=context.company,
        employee_id=payload.employee_id,
        dimension_value_id=payload.dimension_value_id,
        shift_date=payload.shift_date,
        start_time=payload.start_time,
        end_time=payload.end_time,
        break_minutes=payload.break_minutes,
        planned_hours=payload.planned_hours,
        role_label=payload.role_label,
        hourly_cost_estimate=payload.hourly_cost_estimate,
        status_value=payload.status,
        notes=payload.notes,
        created_by_user_id=user.id,
    )
    return _shift_response(shift)


@router.patch(
    "/companies/{company_id}/vaktplan/vakter/{shift_id}",
    summary="Update a work shift",
    openapi_extra=key_write("oppdatere en vakt i vaktplanen"),
)
async def update_vaktplan_shift(
    shift_id: int,
    payload: UpdateWorkShiftRequest,
    context: CurrentCompany,
    db: DbSession,
) -> WorkShiftResponse:
    """Update employee assignment, times, break, role, cost estimate, or status on a shift.

    Returns 404 ``work_shift_not_found`` when missing or belonging to another
    company. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    fields = payload.model_fields_set
    shift = await vaktplan_service.update_shift(
        db,
        company=context.company,
        shift_id=shift_id,
        employee_id=payload.employee_id if "employee_id" in fields else vaktplan_service.UNSET,
        dimension_value_id=payload.dimension_value_id
        if "dimension_value_id" in fields
        else vaktplan_service.UNSET,
        shift_date=payload.shift_date
        if "shift_date" in fields and payload.shift_date is not None
        else vaktplan_service.UNSET,
        start_time=payload.start_time
        if "start_time" in fields and payload.start_time is not None
        else vaktplan_service.UNSET,
        end_time=payload.end_time
        if "end_time" in fields and payload.end_time is not None
        else vaktplan_service.UNSET,
        break_minutes=payload.break_minutes
        if "break_minutes" in fields and payload.break_minutes is not None
        else vaktplan_service.UNSET,
        planned_hours=payload.planned_hours
        if "planned_hours" in fields and payload.planned_hours is not None
        else vaktplan_service.UNSET,
        role_label=payload.role_label
        if "role_label" in fields and payload.role_label is not None
        else vaktplan_service.UNSET,
        hourly_cost_estimate=payload.hourly_cost_estimate
        if "hourly_cost_estimate" in fields and payload.hourly_cost_estimate is not None
        else vaktplan_service.UNSET,
        status_value=payload.status
        if "status" in fields and payload.status is not None
        else vaktplan_service.UNSET,
        notes=payload.notes if "notes" in fields else vaktplan_service.UNSET,
    )
    return _shift_response(shift)


@router.delete(
    "/companies/{company_id}/vaktplan/vakter/{shift_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a work shift",
    openapi_extra=key_write("slette en vakt fra vaktplanen"),
)
async def delete_vaktplan_shift(
    shift_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> None:
    """Delete a work shift (and any associated swap requests) from the company roster.

    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await vaktplan_service.delete_shift(db, company=context.company, shift_id=shift_id)


@router.post(
    "/companies/{company_id}/vaktplan/publiser",
    summary="Publish draft shifts in a week or by shift ids",
    openapi_extra=key_write("publisere vakter i vaktplanen"),
)
async def publish_vaktplan_shifts(
    payload: PublishShiftsRequest,
    context: CurrentCompany,
    db: DbSession,
) -> PublishShiftsResponse:
    """Transition draft shifts (``utkast``) to ``publisert`` for a week or selected ids.

    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    published = await vaktplan_service.publish_shifts(
        db,
        company=context.company,
        week_start=payload.week_start,
        shift_ids=payload.shift_ids,
    )
    return PublishShiftsResponse(
        company_id=context.company.id,
        published_count=len(published),
        shifts=[_shift_response(sh) for sh in published],
    )


# --- Routes: Shift Swap Requests -----------------------------------------------------


@router.get(
    "/companies/{company_id}/vaktplan/bytter",
    summary="List shift swap requests",
    openapi_extra=KEY_READ,
)
async def list_vaktplan_swaps(
    context: CurrentCompany,
    db: DbSession,
    status_filter: Annotated[SwapStatusLiteral | None, Query(alias="status")] = None,
) -> list[ShiftSwapResponse]:
    """List shift swap requests (vaktbytte), optionally filtered by ``status``.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    swaps = await vaktplan_service.list_swap_requests(
        db, company=context.company, status_filter=status_filter
    )
    return [_swap_response(sw) for sw in swaps]


@router.post(
    "/companies/{company_id}/vaktplan/bytter",
    status_code=status.HTTP_201_CREATED,
    summary="Create a shift swap request",
    openapi_extra=key_write("opprette en forespørsel om vaktbytte"),
)
async def create_vaktplan_swap(
    payload: CreateShiftSwapRequest,
    context: CurrentCompany,
    db: DbSession,
) -> ShiftSwapResponse:
    """Request a shift swap for an assigned shift and mark the shift ``bytte_onsket``.

    ``to_employee_id`` may be omitted when asking any colleague or manager to
    assign a replacement upon approval. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    swap = await vaktplan_service.create_swap_request(
        db,
        company=context.company,
        shift_id=payload.shift_id,
        from_employee_id=payload.from_employee_id,
        to_employee_id=payload.to_employee_id,
        reason=payload.reason,
    )
    return _swap_response(swap)


@router.post(
    "/companies/{company_id}/vaktplan/bytter/{swap_id}/behandle",
    summary="Approve or reject a shift swap request",
    openapi_extra=key_write("godkjenne eller avslå et vaktbytte"),
)
async def decide_vaktplan_swap(
    swap_id: int,
    payload: DecideShiftSwapRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ShiftSwapResponse:
    """Approve or reject a pending shift swap request.

    Approving atomically reassigns ``WorkShift.employee_id`` to the replacement
    employee (or makes the shift open if none is given) and restores shift
    status to ``publisert``. Rejecting marks the request ``avslatt`` and keeps
    the original assignment. Requires ``ledger:close``.
    """
    require_permission(context.membership.role, Permission.LEDGER_CLOSE)
    swap = await vaktplan_service.decide_swap_request(
        db,
        company=context.company,
        swap_id=swap_id,
        approve=payload.approve,
        to_employee_id=payload.to_employee_id,
        decided_by_user_id=user.id,
    )
    return _swap_response(swap)


# --- Routes: Consultancy Capacity Planning -------------------------------------------


@router.get(
    "/companies/{company_id}/vaktplan/kapasitet",
    summary="Consultancy capacity utilization matrix across ISO weeks",
    openapi_extra=KEY_READ,
)
async def get_vaktplan_capacity_matrix(
    context: CurrentCompany,
    db: DbSession,
    fra_uke: Annotated[date | None, Query()] = None,
    uker: Annotated[int, Query(ge=1, le=16)] = 4,
) -> CapacityMatrixResponse:
    """Compare weekly project allocations per active employee against normal weekly capacity.

    Uses each employee's configured ``normal_hours_per_week`` from
    ``EmployeeTimeSettings``, falling back to active ``Employment`` FTE hours or
    37.50 Norwegian standard hours. Flags ``overbooked: true`` whenever
    allocated hours exceed 100 % of weekly capacity. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    matrix = await vaktplan_service.get_capacity_matrix(
        db,
        company=context.company,
        start_week_date=fra_uke or oslo_today(),
        weeks=uker,
    )
    return CapacityMatrixResponse(
        company_id=matrix.company_id,
        start_week=matrix.start_week,
        weeks=matrix.weeks,
        rows=[
            EmployeeCapacityRowResponse(
                employee_id=r.employee_id,
                employee_name=r.employee_name,
                normal_hours_per_week=r.normal_hours_per_week,
                weeks=[
                    CapacityWeekCellResponse(
                        week_start=c.week_start,
                        iso_week=c.iso_week,
                        capacity_hours=c.capacity_hours,
                        allocated_hours=c.allocated_hours,
                        available_hours=c.available_hours,
                        utilization_percent=c.utilization_percent,
                        overbooked=c.overbooked,
                        allocations=[
                            AllocationEntryResponse(
                                id=a.id,
                                project_id=a.project_id,
                                project_code=a.project_code,
                                project_name=a.project_name,
                                allocated_hours=a.allocated_hours,
                                notes=a.notes,
                            )
                            for a in c.allocations
                        ],
                    )
                    for c in r.weeks
                ],
                total_allocated_hours=r.total_allocated_hours,
                total_capacity_hours=r.total_capacity_hours,
                average_utilization_percent=r.average_utilization_percent,
                has_overbooking=r.has_overbooking,
            )
            for r in matrix.rows
        ],
        overbooked_cells_count=matrix.overbooked_cells_count,
        total_allocated_hours=matrix.total_allocated_hours,
        total_capacity_hours=matrix.total_capacity_hours,
        overall_utilization_percent=matrix.overall_utilization_percent,
    )


@router.put(
    "/companies/{company_id}/vaktplan/allokeringer",
    summary="Create or update a weekly consultant resource allocation",
    openapi_extra=key_write("lagre ressursallokering for en konsulent"),
)
async def upsert_vaktplan_allocation(
    payload: UpsertResourceAllocationRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ResourceAllocationResponse:
    """Create or update planned hours for one employee on one project for an ISO week.

    ``week_start`` must be a Monday (422 ``invalid_vaktplan_data`` otherwise).
    Upserts on ``(company_id, employee_id, project_id, week_start)``.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    alloc = await vaktplan_service.upsert_allocation(
        db,
        company=context.company,
        employee_id=payload.employee_id,
        project_id=payload.project_id,
        week_start=payload.week_start,
        allocated_hours=payload.allocated_hours,
        notes=payload.notes,
        created_by_user_id=user.id,
    )
    return _allocation_response(alloc)


@router.delete(
    "/companies/{company_id}/vaktplan/allokeringer/{allocation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a consultant resource allocation",
    openapi_extra=key_write("fjerne en ressursallokering"),
)
async def delete_vaktplan_allocation(
    allocation_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> None:
    """Remove a weekly project resource allocation from the capacity plan.

    Returns 404 ``resource_allocation_not_found`` if missing or belonging to
    another company. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await vaktplan_service.delete_allocation(
        db, company=context.company, allocation_id=allocation_id
    )
