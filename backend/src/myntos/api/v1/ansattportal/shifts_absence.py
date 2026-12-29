"""Vaktplan (own shifts, open shifts, swaps) and Ferie & fravær self-service routes."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Query, status
from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_write,
)
from myntos.core.clock import as_utc, oslo_today
from myntos.domain.fravaer import service as fravaer_service
from myntos.domain.fravaer.errors import AbsenceNotFoundError
from myntos.domain.fravaer.models import AbsenceKind, AbsenceRecord, AbsenceStatus
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.models import DimensionValue
from myntos.domain.vaktplan import service as vaktplan_service
from myntos.domain.vaktplan.errors import (
    InvalidVaktplanDataError,
    ShiftStateError,
    WorkShiftNotFoundError,
)
from myntos.domain.vaktplan.models import ShiftSwapRequest, WorkShift, WorkShiftStatus

from .helpers import (
    _absence_response,
    _find_own_employee,
    _is_valid_pg_id,
    _require_own_employee,
    _shift_response,
)
from .schemas import (
    CreateSelfAbsenceRequest,
    PortalAbsenceResponse,
    PortalFerieOverviewResponse,
    PortalShiftListResponse,
    PortalShiftResponse,
    PortalShiftSwapResponse,
    PortalVacationBalanceResponse,
    RequestShiftSwapPayload,
)

router = APIRouter()


# --- Routes: Vaktplan (Own Shifts, Open Shifts & Swaps) ---------------------------------


@router.get(
    "/companies/{company_id}/ansatt/vakter",
    summary="List own published shifts and open shifts",
    openapi_extra=KEY_READ,
)
async def list_own_shifts(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    fra: Annotated[date | None, Query()] = None,
    til: Annotated[date | None, Query()] = None,
) -> PortalShiftListResponse:
    """List the signed-in employee's own published shifts and unassigned open shifts.

    Defaults to a 4-week window starting from Monday of the current week.
    Never exposes colleagues' shifts, draft rosters, or staffing cost estimates.
    Requires ``employee:self:read``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_SELF_READ)
    today = oslo_today()
    if fra is not None:
        vaktplan_service._check_vaktplan_date(fra, label="fra-dato")
    if til is not None:
        vaktplan_service._check_vaktplan_date(til, label="til-dato")
    date_from = fra if fra is not None else (today - timedelta(days=today.weekday()))
    date_to = til if til is not None else (date_from + timedelta(days=27))
    if date_to < date_from:
        raise InvalidVaktplanDataError("til-dato kan ikke være før fra-dato")
    emp = await _find_own_employee(db, company_id=context.company.id, user_id=user.id)
    if emp is None:
        return PortalShiftListResponse(
            company_id=context.company.id,
            date_from=date_from,
            date_to=date_to,
            has_employee_profile=False,
            my_shifts=[],
            open_shifts=[],
        )

    own_rows = list(
        await db.scalars(
            select(WorkShift)
            .options(
                selectinload(WorkShift.dimension_value).selectinload(DimensionValue.dimension_type)
            )
            .where(
                WorkShift.company_id == context.company.id,
                WorkShift.employee_id == emp.id,
                WorkShift.shift_date >= date_from,
                WorkShift.shift_date <= date_to,
                WorkShift.status != WorkShiftStatus.UTKAST.value,
            )
            .order_by(WorkShift.shift_date.asc(), WorkShift.start_time.asc(), WorkShift.id.asc())
            .limit(200)
        )
    )
    open_rows = list(
        await db.scalars(
            select(WorkShift)
            .options(
                selectinload(WorkShift.dimension_value).selectinload(DimensionValue.dimension_type)
            )
            .where(
                WorkShift.company_id == context.company.id,
                WorkShift.employee_id.is_(None),
                WorkShift.shift_date >= date_from,
                WorkShift.shift_date <= date_to,
                WorkShift.status == WorkShiftStatus.PUBLISERT.value,
            )
            .order_by(WorkShift.shift_date.asc(), WorkShift.start_time.asc(), WorkShift.id.asc())
            .limit(200)
        )
    )
    return PortalShiftListResponse(
        company_id=context.company.id,
        date_from=date_from,
        date_to=date_to,
        has_employee_profile=True,
        my_shifts=[_shift_response(s, own_emp_id=emp.id) for s in own_rows],
        open_shifts=[_shift_response(s, own_emp_id=emp.id) for s in open_rows],
    )


@router.post(
    "/companies/{company_id}/ansatt/vakter/{shift_id}/ta",
    summary="Claim an open published shift",
    openapi_extra=key_write("ta en ledig vakt i vaktplanen"),
)
async def claim_open_shift(
    shift_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> PortalShiftResponse:
    """Assign an unassigned open published shift to the signed-in employee.

    Refuses with 404 ``work_shift_not_found`` if the shift does not belong to
    this company or is not an open published shift, and 404
    ``employee_not_found`` if the user is not linked to an employee profile.
    Requires ``employee:self:write``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_SELF_WRITE)
    emp = await _require_own_employee(db, company_id=context.company.id, user_id=user.id)
    if not _is_valid_pg_id(shift_id):
        raise WorkShiftNotFoundError("finner ikke noen ledig vakt med denne id-en")
    shift = await db.scalar(
        select(WorkShift)
        .options(selectinload(WorkShift.dimension_value))
        .where(
            WorkShift.id == shift_id,
            WorkShift.company_id == context.company.id,
        )
    )
    if (
        shift is None
        or shift.employee_id is not None
        or shift.status == WorkShiftStatus.UTKAST.value
    ):
        raise WorkShiftNotFoundError("finner ikke noen ledig vakt med denne id-en")
    if shift.status != WorkShiftStatus.PUBLISERT.value:
        raise ShiftStateError("bare publiserte, ledige vakter kan tas av ansatte")
    # Atomic conditional UPDATE prevents two employees from claiming the same open shift (SEC-40).
    from sqlalchemy import update as sa_update

    claimed = await db.execute(
        sa_update(WorkShift)
        .where(
            WorkShift.id == shift_id,
            WorkShift.company_id == context.company.id,
            WorkShift.employee_id.is_(None),
            WorkShift.status == WorkShiftStatus.PUBLISERT.value,
        )
        .values(employee_id=emp.id)
        .execution_options(synchronize_session="fetch")
    )
    if int(getattr(claimed, "rowcount", 0) or 0) != 1:
        raise WorkShiftNotFoundError("vakten ble nettopp tatt av en annen ansatt")
    # Re-fetch with selectinload instead of db.refresh(shift), which expires
    # relationships and triggers MissingGreenlet when dimension_value_id is set.
    updated_shift = await db.scalar(
        select(WorkShift)
        .options(selectinload(WorkShift.dimension_value))
        .where(WorkShift.id == shift_id, WorkShift.company_id == context.company.id)
        .execution_options(populate_existing=True)
    )
    if updated_shift is None:
        raise WorkShiftNotFoundError("finner ikke vakten")
    return _shift_response(updated_shift, own_emp_id=emp.id)


@router.get(
    "/companies/{company_id}/ansatt/vakter/bytter",
    summary="List own shift swap requests",
    openapi_extra=KEY_READ,
)
async def list_own_shift_swaps(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> list[PortalShiftSwapResponse]:
    """List shift swap requests created by or directed to the signed-in employee.

    Returns an empty list if the user has no linked employee profile. Requires
    ``employee:self:read``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_SELF_READ)
    emp = await _find_own_employee(db, company_id=context.company.id, user_id=user.id)
    if emp is None:
        return []
    swaps = list(
        await db.scalars(
            select(ShiftSwapRequest)
            .options(selectinload(ShiftSwapRequest.shift))
            .where(
                ShiftSwapRequest.company_id == context.company.id,
                or_(
                    ShiftSwapRequest.from_employee_id == emp.id,
                    ShiftSwapRequest.to_employee_id == emp.id,
                ),
            )
            .order_by(ShiftSwapRequest.created_at.desc(), ShiftSwapRequest.id.desc())
            .limit(200)
        )
    )
    return [
        PortalShiftSwapResponse(
            id=sw.id,
            company_id=sw.company_id,
            shift_id=sw.shift_id,
            shift_date=sw.shift.shift_date,
            start_time=sw.shift.start_time,
            end_time=sw.shift.end_time,
            role_label=sw.shift.role_label,
            status=sw.status,
            reason=sw.reason,
            decided_at=as_utc(sw.decided_at) if sw.decided_at is not None else None,
            created_at=as_utc(sw.created_at),
        )
        for sw in swaps
    ]


@router.post(
    "/companies/{company_id}/ansatt/vakter/{shift_id}/bytte",
    status_code=status.HTTP_201_CREATED,
    summary="Request shift swap for own shift",
    openapi_extra=key_write("be om vaktbytte for egen vakt"),
)
async def request_own_shift_swap(
    shift_id: int,
    payload: RequestShiftSwapPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> PortalShiftSwapResponse:
    """Request a manager-approved shift swap for one of the signed-in employee's own shifts.

    Marks the shift ``bytte_onsket`` for a manager to approve and reassign.
    Refuses with 404 ``work_shift_not_found`` if the shift is not assigned to
    the caller or does not belong to this company. Requires
    ``employee:self:write``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_SELF_WRITE)
    emp = await _require_own_employee(db, company_id=context.company.id, user_id=user.id)
    if not _is_valid_pg_id(shift_id):
        raise WorkShiftNotFoundError("finner ikke vakten din")
    shift = await db.scalar(
        select(WorkShift)
        .where(
            WorkShift.id == shift_id,
            WorkShift.company_id == context.company.id,
            WorkShift.employee_id == emp.id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if shift is None or shift.status == WorkShiftStatus.UTKAST.value:
        raise WorkShiftNotFoundError("finner ikke vakten din")
    if shift.status != WorkShiftStatus.PUBLISERT.value:
        raise ShiftStateError("kan bare be om bytte på en publisert vakt")
    swap = await vaktplan_service.create_swap_request(
        db,
        company=context.company,
        shift_id=shift.id,
        from_employee_id=emp.id,
        to_employee_id=None,
        reason=payload.reason,
    )
    return PortalShiftSwapResponse(
        id=swap.id,
        company_id=swap.company_id,
        shift_id=swap.shift_id,
        shift_date=swap.shift.shift_date,
        start_time=swap.shift.start_time,
        end_time=swap.shift.end_time,
        role_label=swap.shift.role_label,
        status=swap.status,
        reason=swap.reason,
        decided_at=as_utc(swap.decided_at) if swap.decided_at is not None else None,
        created_at=as_utc(swap.created_at),
    )


# --- Routes: Ferie & fravær (Own Balance & Absence Requests) ----------------------------


@router.get(
    "/companies/{company_id}/ansatt/ferie",
    summary="Get own vacation balance and absence history",
    openapi_extra=KEY_READ,
)
async def get_own_ferie_overview(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2150)] = None,
) -> PortalFerieOverviewResponse:
    """Return the signed-in employee's own annual vacation balance and absence records.

    Applies Norwegian ferieloven §§ 5 & 7 (25 days / 31 days for 60+, carryover
    up to 12 days) and Norwegian public holiday workday counting. Never exposes
    colleagues' absences or sick leaves. Requires ``employee:self:read``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_SELF_READ)
    year = aar if aar is not None else oslo_today().year
    emp = await _find_own_employee(db, company_id=context.company.id, user_id=user.id)
    if emp is None:
        return PortalFerieOverviewResponse(
            company_id=context.company.id,
            year=year,
            has_employee_profile=False,
            balance=None,
            absences=[],
        )

    balances = await fravaer_service.get_vacation_balances(db, context.company, year)
    own_bal = next((b for b in balances if b.employee_id == emp.id), None)
    absences = await fravaer_service.list_absences(
        db,
        company=context.company,
        employee_id=emp.id,
        from_date=date(year, 1, 1),
        to_date=date(year, 12, 31),
    )
    return PortalFerieOverviewResponse(
        company_id=context.company.id,
        year=year,
        has_employee_profile=True,
        balance=(
            PortalVacationBalanceResponse(
                year=own_bal.year,
                statutory_days=own_bal.statutory_days,
                extra_days=own_bal.extra_days,
                entitled_days=own_bal.entitled_days,
                transferred_days=own_bal.transferred_days,
                total_available_days=own_bal.total_available_days,
                used_days=own_bal.used_days,
                planned_days=own_bal.planned_days,
                remaining_days=own_bal.remaining_days,
            )
            if own_bal is not None
            else None
        ),
        absences=[_absence_response(a) for a in absences],
    )


@router.post(
    "/companies/{company_id}/ansatt/fravaer",
    status_code=status.HTTP_201_CREATED,
    summary="Submit own vacation or absence request",
    openapi_extra=key_write("sende inn egen ferie- eller fraværsmelding"),
)
async def create_own_absence(
    payload: CreateSelfAbsenceRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> PortalAbsenceResponse:
    """Submit a vacation request (``ferie``), ``egenmelding``, ``avspasering``, or leave.

    Always starts in status ``sokt`` for manager approval; employees cannot
    self-approve. Automatically calculates Norwegian workdays excluding weekends
    and public holidays and checks for overlapping spells. Requires
    ``employee:self:write``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_SELF_WRITE)
    emp = await _require_own_employee(db, company_id=context.company.id, user_id=user.id)
    record = await fravaer_service.create_absence(
        db,
        company=context.company,
        employee_id=emp.id,
        kind=AbsenceKind(payload.kind).value,
        start_date=payload.start_date,
        end_date=payload.end_date,
        status=AbsenceStatus.SOKT.value,
        degree_percent=payload.degree_percent,
        notes=payload.notes,
        user_id=user.id,
    )
    return _absence_response(record)


@router.delete(
    "/companies/{company_id}/ansatt/fravaer/{absence_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Cancel own unapproved absence request",
    openapi_extra=key_write("trekke tilbake egen ubehandlet fraværssøknad"),
)
async def cancel_own_absence(
    absence_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> None:
    """Delete one of the signed-in employee's own pending (``sokt`` or ``utkast``) requests.

    Returns 404 ``absence_not_found`` for another employee's record or another
    company, and 409 ``absence_state`` if already approved. Requires
    ``employee:self:write``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_SELF_WRITE)
    emp = await _require_own_employee(db, company_id=context.company.id, user_id=user.id)
    if not _is_valid_pg_id(absence_id):
        raise AbsenceNotFoundError("finner ikke fraværssøknaden din")
    rec = await db.scalar(
        select(AbsenceRecord).where(
            AbsenceRecord.id == absence_id,
            AbsenceRecord.company_id == context.company.id,
            AbsenceRecord.employee_id == emp.id,
        )
    )
    if rec is None:
        raise AbsenceNotFoundError("finner ikke fraværssøknaden din")
    await fravaer_service.delete_absence(
        db,
        company=context.company,
        absence_id=rec.id,
        allowed_statuses=(AbsenceStatus.SOKT.value, AbsenceStatus.UTKAST.value),
    )
