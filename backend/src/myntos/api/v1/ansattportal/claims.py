"""Utlegg & reise (own expense and travel claims) self-service routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Query, UploadFile, status
from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_write,
)
from myntos.api.files import read_upload_capped
from myntos.core.clock import oslo_today
from myntos.db.session import release_db_before_io
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.reise import rates as reise_rates
from myntos.domain.reise import service as reise_service
from myntos.domain.reise.errors import (
    ClaimNotBookableError,
    ClaimNotDeletableError,
    TravelClaimNotFoundError,
)
from myntos.domain.reise.models import ClaimStatus, ClaimType, TravelClaim
from myntos.domain.timer import self_service as timer_self_service

from .helpers import _claim_response, _find_own_employee, _is_own_claim, _is_valid_pg_id
from .schemas import (
    CreateSelfClaimRequest,
    PortalClaimAttachmentResponse,
    PortalClaimResponse,
    PortalDiettRateResponse,
    PortalTravelRatesResponse,
)

router = APIRouter()


@router.get(
    "/companies/{company_id}/ansatt/utlegg/satser",
    summary="Get statutory Norwegian travel and mileage rates",
    openapi_extra=KEY_READ,
)
async def get_own_travel_rates(
    context: CurrentCompany,
    aar: Annotated[int | None, Query(ge=2026, le=2100)] = None,
) -> PortalTravelRatesResponse:
    """Return Norwegian statutory mileage, diett, and nattillegg rates for ``aar``.

    Public statutory rates used when drafting an employee ``reiseregning`` or
    ``utlegg`` on ``ansatt.myntos.no``. Requires ``employee:self:read``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_SELF_READ)
    year = aar if aar is not None else oslo_today().year
    table = reise_rates.rates_for_year(year)
    return PortalTravelRatesResponse(
        company_id=context.company.id,
        year=table.year,
        provisional=table.provisional,
        km_tax_free=table.km_tax_free,
        km_statens=table.km_statens,
        km_passenger_supplement=table.km_passenger_supplement,
        km_trailer_supplement=table.km_trailer_supplement,
        km_off_road_supplement=table.km_off_road_supplement,
        nattillegg_ulegitimert=table.nattillegg_ulegitimert,
        diett=[
            PortalDiettRateResponse(
                code=entry.code,
                label=entry.label,
                tax_free=entry.tax_free,
                statens=entry.statens,
            )
            for entry in table.diett.values()
        ],
    )


@router.get(
    "/companies/{company_id}/ansatt/utlegg",
    summary="List own expense and travel claims",
    openapi_extra=KEY_READ,
)
async def list_own_claims(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> list[PortalClaimResponse]:
    """List strictly the signed-in user's own travel claims and expense outlays (utlegg).

    Never returns colleagues' claims, general-ledger account numbers, or
    internal voucher IDs. Requires ``employee:self:read``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_SELF_READ)
    emp = await _find_own_employee(db, company_id=context.company.id, user_id=user.id)
    emp_id = emp.id if emp is not None else None
    owner_clause = (
        or_(
            TravelClaim.employee_id == emp_id,
            TravelClaim.employee_id.is_(None) & (TravelClaim.created_by_user_id == user.id),
        )
        if emp_id is not None
        else (TravelClaim.employee_id.is_(None) & (TravelClaim.created_by_user_id == user.id))
    )
    rows = list(
        await db.scalars(
            select(TravelClaim)
            .options(selectinload(TravelClaim.items))
            .where(TravelClaim.company_id == context.company.id, owner_clause)
            .order_by(TravelClaim.created_at.desc(), TravelClaim.id.desc())
            .limit(200)
        )
    )
    views = await reise_service.hydrate_claims(db, company=context.company, claims=rows)
    can_write = has_permission(context.membership.role, Permission.EMPLOYEE_SELF_WRITE)
    return [_claim_response(view, can_write=can_write) for view in views]


@router.post(
    "/companies/{company_id}/ansatt/utlegg",
    status_code=status.HTTP_201_CREATED,
    summary="Submit own draft expense outlay or travel claim",
    openapi_extra=key_write("registrere eget utlegg eller reiseregning"),
)
async def create_own_claim(
    payload: CreateSelfClaimRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> PortalClaimResponse:
    """Create a draft ``utlegg`` or ``reiseregning`` owned by the signed-in user.

    Automatically attaches the user's name and linked ``Employee`` row (when
    present), computes statutory tax-free/taxable splits server-side, and leaves
    the claim in ``utkast`` status for finance/admin approval and booking on
    ``myntos.no/reise/``. Requires ``employee:self:write``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_SELF_WRITE)
    for pid in sorted({it.project_id for it in payload.items if it.project_id is not None}):
        # Enforce project member allow-lists (restrict_members) and active status so
        # an employee cannot attach expenses to restricted projects they cannot view.
        await timer_self_service.assert_project_allowed(
            db,
            company=context.company,
            user=user,
            role=context.membership.role,
            project_id=pid,
        )
    emp = await _find_own_employee(db, company_id=context.company.id, user_id=user.id)
    claimant_name = emp.full_name if emp is not None else user.full_name
    claim_input = reise_service.ClaimInput(
        claim_type=ClaimType(payload.claim_type),
        claimant_name=claimant_name,
        title=payload.title,
        employee_id=emp.id if emp is not None else None,
        purpose=payload.purpose,
        departure_at=payload.departure_at,
        return_at=payload.return_at,
        destination=payload.destination,
        rate_scheme=payload.rate_scheme,
        items=tuple(
            reise_service.ClaimItemInput(
                item_kind=it.item_kind,
                occurred_on=it.occurred_on,
                description=it.description,
                from_place=it.from_place,
                to_place=it.to_place,
                vehicle_reg=it.vehicle_reg,
                km=it.km,
                started_at=it.started_at,
                ended_at=it.ended_at,
                odometer_start=it.odometer_start,
                odometer_end=it.odometer_end,
                tracking_source=it.tracking_source,
                project_id=it.project_id,
                passengers=it.passengers,
                trailer=it.trailer,
                off_road=it.off_road,
                diett_type=it.diett_type,
                country_code=it.country_code,
                quantity=it.quantity,
                breakfast_covered=it.breakfast_covered,
                lunch_covered=it.lunch_covered,
                dinner_covered=it.dinner_covered,
                gross_amount=it.gross_amount,
                currency=it.currency,
                foreign_amount=it.foreign_amount,
                tax_code=None,
                account_number=None,
            )
            for it in payload.items
        ),
    )
    claim = await reise_service.create_claim(
        db, company=context.company, data=claim_input, created_by_user_id=user.id
    )
    view = await reise_service.get_claim(db, company=context.company, claim_id=claim.id)
    return _claim_response(view)


@router.delete(
    "/companies/{company_id}/ansatt/utlegg/{claim_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete own draft expense or travel claim",
    openapi_extra=key_write("slette eget utkast til utlegg eller reiseregning"),
)
async def delete_own_claim(
    claim_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> None:
    """Delete one of the signed-in user's own ``utkast`` claims.

    Returns 404 ``travel_claim_not_found`` for another employee's claim or
    another company, and 409 ``claim_not_deletable`` once approved or booked.
    Requires ``employee:self:write``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_SELF_WRITE)
    if not _is_valid_pg_id(claim_id):
        raise TravelClaimNotFoundError("finner ikke utlegget eller reiseregningen")
    emp = await _find_own_employee(db, company_id=context.company.id, user_id=user.id)
    emp_id = emp.id if emp is not None else None
    claim = await reise_service.get_claim_row(
        db, company=context.company, claim_id=claim_id, for_update=True
    )
    if not _is_own_claim(claim, user_id=user.id, own_emp_id=emp_id):
        raise TravelClaimNotFoundError("finner ikke utlegget eller reiseregningen")
    if claim.status != ClaimStatus.UTKAST.value:
        raise ClaimNotDeletableError("bare utkast kan slettes av innsender")
    await reise_service.delete_claim(db, company=context.company, claim_id=claim.id)


@router.post(
    "/companies/{company_id}/ansatt/utlegg/{claim_id}/vedlegg",
    status_code=status.HTTP_201_CREATED,
    summary="Attach receipt to own booked expense or travel claim",
    openapi_extra=key_write("legge ved kvittering på eget utlegg", always_approve=True),
)
async def attach_own_claim_receipt(
    claim_id: int,
    file: Annotated[UploadFile, File()],
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> PortalClaimAttachmentResponse:
    """Attach a receipt PDF or image to one of the signed-in user's own booked claims.

    Returns 404 ``travel_claim_not_found`` if the claim does not belong to the
    caller, or 409 ``claim_not_bookable`` if the claim has not yet been booked
    into a voucher. Requires ``employee:self:write``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_SELF_WRITE)
    if not _is_valid_pg_id(claim_id):
        raise TravelClaimNotFoundError("finner ikke utlegget eller reiseregningen")
    emp = await _find_own_employee(db, company_id=context.company.id, user_id=user.id)
    emp_id = emp.id if emp is not None else None
    claim = await reise_service.get_claim_row(db, company=context.company, claim_id=claim_id)
    if not _is_own_claim(claim, user_id=user.id, own_emp_id=emp_id):
        raise TravelClaimNotFoundError("finner ikke utlegget eller reiseregningen")
    if claim.transaction_pk is None:
        raise ClaimNotBookableError(
            "kravet må bokføres før kvitteringer kan legges i bilagsarkivet"
        )
    await release_db_before_io(db)
    content = await read_upload_capped(file, max_bytes=MAX_ATTACHMENT_BYTES)
    # Re-verify employee linkage and claim ownership with populate_existing=True
    # after upload I/O so expire_on_commit=False cannot return stale ownership
    # state if the employee was unlinked or the claim reassigned during streaming.
    emp_after = await _find_own_employee(
        db, company_id=context.company.id, user_id=user.id, populate_existing=True
    )
    emp_after_id = emp_after.id if emp_after is not None else None
    claim_after = await db.scalar(
        select(TravelClaim)
        .where(TravelClaim.id == claim_id, TravelClaim.company_id == context.company.id)
        .execution_options(populate_existing=True)
    )
    if claim_after is None or not _is_own_claim(
        claim_after, user_id=user.id, own_emp_id=emp_after_id
    ):
        raise TravelClaimNotFoundError("finner ikke utlegget eller reiseregningen")
    if claim_after.transaction_pk is None:
        raise ClaimNotBookableError(
            "kravet må bokføres før kvitteringer kan legges i bilagsarkivet"
        )
    attachment = await reise_service.attach_receipt(
        db,
        storage,
        company=context.company,
        claim_id=claim_after.id,
        content=content,
        filename=file.filename or "kvittering",
        uploaded_by_user_id=user.id,
    )
    # reise_service.attach_receipt releases the DB connection again before R2
    # upload and then re-locks TravelClaim FOR UPDATE inside the same uncommitted
    # transaction. Re-verify ownership before returning so an unlink or claim
    # reassignment during R2 I/O rolls back the DB link and cleans up the blob.
    emp_final = await _find_own_employee(
        db, company_id=context.company.id, user_id=user.id, populate_existing=True
    )
    emp_final_id = emp_final.id if emp_final is not None else None
    claim_final = await db.scalar(
        select(TravelClaim)
        .where(TravelClaim.id == claim_id, TravelClaim.company_id == context.company.id)
        .execution_options(populate_existing=True)
    )
    if claim_final is None or not _is_own_claim(
        claim_final, user_id=user.id, own_emp_id=emp_final_id
    ):
        await bilag_service.cleanup_orphan_blobs(db, storage, [attachment.storage_key])
        raise TravelClaimNotFoundError("finner ikke utlegget eller reiseregningen")
    return PortalClaimAttachmentResponse(
        id=attachment.id,
        filename=attachment.filename,
        content_type=attachment.content_type,
        byte_size=attachment.byte_size,
    )
