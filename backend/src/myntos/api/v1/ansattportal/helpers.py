"""Shared internal helpers and response serializers for Ansattportal."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import as_utc
from myntos.domain.fravaer.models import AbsenceRecord
from myntos.domain.lonn.errors import EmployeeNotFoundError
from myntos.domain.lonn.models import Employee
from myntos.domain.reise import service as reise_service
from myntos.domain.reise.models import ClaimStatus, TravelClaim
from myntos.domain.timer.self_service import resolve_own_employee
from myntos.domain.vaktplan.models import WorkShift

from .schemas import (
    PortalAbsenceResponse,
    PortalClaimAttachmentResponse,
    PortalClaimItemResponse,
    PortalClaimResponse,
    PortalShiftResponse,
)

_MAX_PG_INT32 = 2_147_483_647


def _is_valid_pg_id(value: int) -> bool:
    """True when ``value`` fits a positive PostgreSQL signed 32-bit PK (``INT4``)."""
    return 1 <= value <= _MAX_PG_INT32


async def _find_own_employee(
    db: AsyncSession,
    *,
    company_id: int,
    user_id: int,
    populate_existing: bool = False,
) -> Employee | None:
    return await resolve_own_employee(
        db, company_id=company_id, user_id=user_id, populate_existing=populate_existing
    )


async def _require_own_employee(db: AsyncSession, *, company_id: int, user_id: int) -> Employee:
    """Resolve the single ``Employee`` linked to ``user_id`` on ``company_id``, or 404."""
    emp = await _find_own_employee(db, company_id=company_id, user_id=user_id)
    if emp is None:
        raise EmployeeNotFoundError(
            "brukerkontoen din er ikke koblet til en ansattprofil i dette selskapet"
        )
    return emp


def _shift_response(shift: WorkShift, *, own_emp_id: int | None) -> PortalShiftResponse:
    dept: str | None = None
    if shift.dimension_value is not None:
        dept = f"{shift.dimension_value.value} {shift.dimension_value.description}".strip()
    return PortalShiftResponse(
        id=shift.id,
        company_id=shift.company_id,
        shift_date=shift.shift_date,
        start_time=shift.start_time,
        end_time=shift.end_time,
        break_minutes=shift.break_minutes,
        planned_hours=shift.planned_hours,
        role_label=shift.role_label,
        department_label=dept,
        status=shift.status,
        is_open=shift.employee_id is None,
        is_mine=own_emp_id is not None and shift.employee_id == own_emp_id,
        notes=shift.notes,
    )


def _absence_response(rec: AbsenceRecord) -> PortalAbsenceResponse:
    return PortalAbsenceResponse(
        id=rec.id,
        company_id=rec.company_id,
        kind=rec.kind,
        status=rec.status,
        start_date=rec.start_date,
        end_date=rec.end_date,
        workdays=rec.workdays,
        degree_percent=rec.degree_percent,
        notes=rec.notes,
        rejection_reason=rec.rejection_reason,
        created_at=as_utc(rec.created_at),
    )


def _claim_response(
    view: reise_service.ClaimView, *, can_write: bool = True
) -> PortalClaimResponse:
    return PortalClaimResponse(
        id=view.id,
        company_id=view.company_id,
        claim_number=view.claim_number,
        claim_type=view.claim_type.value,
        status=view.status.value,
        title=view.title,
        purpose=view.purpose,
        departure_at=as_utc(view.departure_at) if view.departure_at is not None else None,
        return_at=as_utc(view.return_at) if view.return_at is not None else None,
        destination=view.destination,
        total_amount=view.total_amount,
        tax_free_amount=view.tax_free_amount,
        taxable_amount=view.taxable_amount,
        can_delete=can_write and view.status is ClaimStatus.UTKAST,
        can_attach_receipt=can_write and view.transaction_id is not None,
        created_at=as_utc(view.created_at),
        items=[
            PortalClaimItemResponse(
                id=it.id,
                line_no=it.line_no,
                item_kind=it.item_kind.value,
                occurred_on=it.occurred_on,
                description=it.description,
                from_place=it.from_place,
                to_place=it.to_place,
                km=it.km,
                diett_type=it.diett_type.value if it.diett_type is not None else None,
                quantity=it.quantity,
                gross_amount=it.gross_amount,
                currency=it.currency,
                foreign_amount=it.foreign_amount,
                tax_free_amount=it.tax_free_amount,
                taxable_amount=it.taxable_amount,
            )
            for it in view.items
        ],
        attachments=[
            PortalClaimAttachmentResponse(
                id=att.id,
                filename=att.filename,
                content_type=att.content_type,
                byte_size=att.byte_size,
            )
            for att in view.attachments
        ],
    )


def _is_own_claim(claim: TravelClaim, *, user_id: int, own_emp_id: int | None) -> bool:
    if own_emp_id is not None and claim.employee_id == own_emp_id:
        return True
    # Only fall back to created_by_user_id when the claim is not assigned to an
    # employee row, so a claim filed by an admin on behalf of a colleague never
    # leaks back to that admin if they use self-service endpoints.
    return claim.employee_id is None and claim.created_by_user_id == user_id
