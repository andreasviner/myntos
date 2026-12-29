"""Vacation balance, absence record lifecycle, NAV refund booking, and follow-up routes."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_post,
    key_write,
)
from myntos.core.clock import oslo_today
from myntos.domain.fravaer import service
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.posting import ZERO

from .helpers import _absence_response, _balance_response
from .schemas import (
    AbsenceListResponse,
    AbsenceNavRefundResponse,
    AbsenceRecordResponse,
    CreateAbsenceRequest,
    CreateNavRefundFromAbsenceRequest,
    FollowupMilestoneResponse,
    RejectAbsenceRequest,
    SickLeaveFollowupCaseResponse,
    SickLeaveFollowupListResponse,
    UpdateAbsenceRequest,
    UpsertVacationEntitlementRequest,
    VacationBalanceListResponse,
    VacationBalanceResponse,
)

router = APIRouter(tags=["fravaer"])


# --- Routes: Vacation balances & entitlements -----------------------------------------


@router.get(
    "/companies/{company_id}/fravaer/feriesaldo",
    summary="List vacation balances per employee",
    openapi_extra=KEY_READ,
)
async def list_vacation_balances(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int | None, Query(ge=2000, le=2150)] = None,
) -> VacationBalanceListResponse:
    """List annual vacation balances for every active employee in the company.

    Automatically computes statutory Norwegian vacation days per ferieloven § 5
    (25 days, or 31 days starting the calendar year an employee turns 60 from
    ``Employee.birth_date``), adds carried-over days (``transferred_days``, max
    12 per ferieloven § 7) and extra contractual days, and subtracts approved
    (``used_days``) and pending/draft (``planned_days``) vacation workdays.
    Defaults to the current calendar year when ``year`` is omitted. Needs
    ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    target_year = year if year is not None else oslo_today().year
    views = await service.get_vacation_balances(db, context.company, target_year)
    return VacationBalanceListResponse(
        company_id=context.company.id,
        year=target_year,
        total_entitled_days=sum(v.entitled_days for v in views),
        total_transferred_days=sum(v.transferred_days for v in views),
        total_used_days=sum((v.used_days for v in views), ZERO),
        total_planned_days=sum((v.planned_days for v in views), ZERO),
        total_remaining_days=sum((v.remaining_days for v in views), ZERO),
        balances=[_balance_response(context.company.id, v) for v in views],
    )


@router.put(
    "/companies/{company_id}/fravaer/feriesaldo",
    summary="Upsert employee vacation entitlement",
    openapi_extra=key_write("oppdatere ferierettigheter og overført ferie for en ansatt"),
)
async def upsert_vacation_entitlement(
    payload: UpsertVacationEntitlementRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> VacationBalanceResponse:
    """Create or update an employee's vacation entitlement and carryover for a calendar year.

    If ``statutory_days`` is omitted, defaults to 25 (or 31 for employees age
    60+ per ferieloven § 5). Enforces the Norwegian statutory maximum of 12
    carried-over working days (``transferred_days`` 0..12 per ferieloven § 7).
    Refusals: 404 ``employee_not_found``, 422 ``invalid_absence_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view = await service.upsert_vacation_entitlement(
        db,
        company=context.company,
        employee_id=payload.employee_id,
        year=payload.year,
        statutory_days=payload.statutory_days,
        transferred_days=payload.transferred_days,
        extra_days=payload.extra_days,
        user_id=user.id,
    )
    return _balance_response(context.company.id, view)


# --- Routes: Absence records & approval queue -----------------------------------------


@router.get(
    "/companies/{company_id}/fravaer/registreringer",
    summary="List absence records",
    openapi_extra=KEY_READ,
)
async def list_absence_records(
    context: CurrentCompany,
    db: DbSession,
    employee_id: Annotated[int | None, Query()] = None,
    kind: Annotated[str | None, Query()] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    year: Annotated[int | None, Query(ge=2000, le=2150)] = None,
    from_date: Annotated[date | None, Query()] = None,
    to_date: Annotated[date | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
) -> AbsenceListResponse:
    """List vacation requests, sick leaves, parental leave, and other absences for the company.

    Supports filtering by ``employee_id``, ``kind`` (``ferie``, ``egenmelding``,
    ``sykemelding``, ``omsorgsdager``, ``foreldrepermisjon``, ``ulonnet_permisjon``,
    ``avspasering``), ``status`` (``utkast``, ``sokt``, ``godkjent``, ``avslatt``,
    ``kansellert``), ``year``, and date window (``from_date`` / ``to_date``).
    Paginate with ``limit`` (1 to 500, default 100) and ``offset``.
    Also reports ``pending_count`` (requests awaiting approval) and
    ``active_sick_count`` as of today over the full filtered set. Needs
    ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_absences(
        db,
        context.company,
        employee_id=employee_id,
        kind=kind,
        status=status_filter,
        year=year,
        from_date=from_date,
        to_date=to_date,
        limit=limit,
        offset=offset,
    )
    pending_count, active_sick_count = await service.count_absence_headlines(
        db,
        context.company,
        today=oslo_today(),
        employee_id=employee_id,
        kind=kind,
        status=status_filter,
        year=year,
        from_date=from_date,
        to_date=to_date,
    )
    return AbsenceListResponse(
        company_id=context.company.id,
        pending_count=pending_count,
        active_sick_count=active_sick_count,
        items=[_absence_response(r) for r in rows],
    )


@router.post(
    "/companies/{company_id}/fravaer/registreringer",
    status_code=status.HTTP_201_CREATED,
    summary="Create an absence record or request",
    openapi_extra=key_write("registrere et fravær eller en feriesøknad"),
)
async def create_absence_record(
    payload: CreateAbsenceRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AbsenceRecordResponse:
    """Register a new absence record or vacation request for an employee.

    Automatically counts Norwegian business days (excluding weekends and all 12
    official Norwegian public holidays) scaled by ``degree_percent`` unless
    ``workdays`` is explicitly overridden. Rejects overlapping non-cancelled /
    non-rejected absences for the same employee with 409 ``absence_overlap``.
    For sick leave (``egenmelding`` and ``sykemelding``), automatically splits
    calendar days between the 16-day employer period (``employer_period_days``,
    folketrygdloven § 8-19) and NAV reimbursement days (``nav_period_days``),
    carrying forward employer days across contiguous spells separated by fewer
    than 16 calendar days. Refusals: 404 ``employee_not_found``, 409
    ``absence_overlap``, 422 ``invalid_absence_data``. Needs ``ledger:write``;
    keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.create_absence(
        db,
        company=context.company,
        employee_id=payload.employee_id,
        kind=payload.kind,
        start_date=payload.start_date,
        end_date=payload.end_date,
        status=payload.status,
        workdays=payload.workdays,
        degree_percent=payload.degree_percent,
        notes=payload.notes,
        user_id=user.id,
    )
    return _absence_response(row)


@router.get(
    "/companies/{company_id}/fravaer/registreringer/{absence_id}",
    summary="Get one absence record",
    openapi_extra=KEY_READ,
)
async def get_absence_record(
    absence_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> AbsenceRecordResponse:
    """Return one absence record scoped strictly to ``company_id``.

    Returns 404 ``absence_not_found`` when ``absence_id`` does not exist or
    belongs to another company. Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    row = await service.get_absence(db, context.company, absence_id)
    return _absence_response(row)


@router.patch(
    "/companies/{company_id}/fravaer/registreringer/{absence_id}",
    summary="Update or cancel an absence record",
    openapi_extra=key_write("endre eller kansellere en fraværsregistrering"),
)
async def update_absence_record(
    absence_id: int,
    payload: UpdateAbsenceRequest,
    context: CurrentCompany,
    db: DbSession,
) -> AbsenceRecordResponse:
    """Edit an ``utkast``/``sokt`` absence record or set status to ``kansellert``.

    Changing ``start_date``, ``end_date``, or ``degree_percent`` automatically
    recalculates Norwegian workdays (unless ``workdays`` is supplied) and
    re-checks employee overlaps and 16-day employer-period totals. Approved
    absences cannot be edited in place, but may be cancelled (``status="kansellert"``)
    if no NAV refund claim is linked. Refusals: 404 ``absence_not_found``, 409
    ``absence_overlap`` or ``absence_state``, 422 ``invalid_absence_data``.
    Needs ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.update_absence(
        db,
        company=context.company,
        absence_id=absence_id,
        kind=payload.kind,
        start_date=payload.start_date,
        end_date=payload.end_date,
        workdays=payload.workdays,
        recalculate_workdays=payload.recalculate_workdays,
        degree_percent=payload.degree_percent,
        notes=payload.notes,
        clear_notes=payload.clear_notes,
        status=payload.status,
    )
    return _absence_response(row)


@router.delete(
    "/companies/{company_id}/fravaer/registreringer/{absence_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an absence record",
    openapi_extra=key_write("slette en fraværsregistrering"),
)
async def delete_absence_record(
    absence_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Delete a non-approved absence record (``utkast``, ``sokt``, ``avslatt``, or ``kansellert``).

    Refuses approved absences (cancel via ``PATCH`` instead so audit history is
    preserved) and any record linked to a NAV refund claim with 409
    ``absence_state``. Refusals: 404 ``absence_not_found``, 409 ``absence_state``.
    Needs ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_absence(db, company=context.company, absence_id=absence_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/companies/{company_id}/fravaer/registreringer/{absence_id}/godkjenn",
    summary="Approve an absence request",
    openapi_extra=key_post("godkjenne en fraværs- eller feriesøknad"),
)
async def approve_absence_record(
    absence_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AbsenceRecordResponse:
    """Approve a pending (``utkast`` or ``sokt``) absence or vacation request.

    Stamps ``approved_by_user_id`` and ``approved_at``, moves vacation days from
    ``planned_days`` to ``used_days``, and enables 1-click NAV refund creation
    for eligible sick/parental leaves. Refusals: 404 ``absence_not_found``,
    409 ``absence_state``. Needs ``ledger:close``; keys need ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_CLOSE)
    row = await service.approve_absence(
        db,
        company=context.company,
        absence_id=absence_id,
        user_id=user.id,
    )
    return _absence_response(row)


@router.post(
    "/companies/{company_id}/fravaer/registreringer/{absence_id}/avvis",
    summary="Reject an absence request",
    openapi_extra=key_write("avslå en fraværs- eller feriesøknad"),
)
async def reject_absence_record(
    absence_id: int,
    payload: RejectAbsenceRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AbsenceRecordResponse:
    """Reject a pending (``utkast`` or ``sokt``) absence request with a written reason.

    Releases the employee's dates (no longer blocking overlaps) and vacation
    balance. Refusals: 404 ``absence_not_found``, 409 ``absence_state``, 422
    ``invalid_absence_data``. Needs ``ledger:close``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_CLOSE)
    row = await service.reject_absence(
        db,
        company=context.company,
        absence_id=absence_id,
        reason=payload.reason,
        user_id=user.id,
    )
    return _absence_response(row)


@router.post(
    "/companies/{company_id}/fravaer/registreringer/{absence_id}/nav-refusjon",
    status_code=status.HTTP_201_CREATED,
    summary="Create and book a NAV refund claim from an approved absence",
    openapi_extra=key_post("opprette og bokføre NAV-refusjonskrav fra godkjent fravær"),
)
async def create_nav_refund_from_absence_record(
    absence_id: int,
    payload: CreateNavRefundFromAbsenceRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AbsenceNavRefundResponse:
    """Book a NAV refund claim (1579 / 5800|5820 + AGA) directly from an approved absence.

    Eligible only for approved ``sykemelding`` (days beyond the 16-day employer
    period) and ``foreldrepermisjon`` absences with ``nav_period_days > 0`` and
    no linked refund claim. If ``refund_amount`` is omitted, estimates the NAV
    portion from the employee's 3-month salary (capped at 6G/12 per
    folketrygdloven § 8-10) prorated by Norwegian workdays in the NAV period.
    Posts the immutable double-entry voucher in journal ``LONN`` (enforcing open
    financial year and monthly period locks) and links ``nav_refund_claim_id``
    back to the absence record. Needs ``ledger:write``; keys need ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    absence, claim = await service.create_nav_refund_from_absence(
        db,
        company=context.company,
        absence_id=absence_id,
        refund_amount=payload.refund_amount,
        feriepenger_refund_amount=payload.feriepenger_refund_amount,
        booked_date=payload.booked_date,
        reference=payload.reference,
        note=payload.note,
        user_id=user.id,
    )
    return AbsenceNavRefundResponse(
        company_id=context.company.id,
        absence=_absence_response(absence),
        nav_refund_claim_id=claim.id,
        kind=claim.kind,
        period_from=claim.period_from,
        period_to=claim.period_to,
        booked_date=claim.booked_date,
        refund_amount=claim.refund_amount,
        feriepenger_refund_amount=claim.feriepenger_refund_amount,
        total_refund_amount=claim.refund_amount + claim.feriepenger_refund_amount,
        aga_refund_amount=claim.aga_refund_amount,
        accrual_voucher_id=claim.accrual_voucher_id,
        status=claim.status,
    )


# --- Routes: Statutory sick-leave follow-ups ------------------------------------------


@router.get(
    "/companies/{company_id}/fravaer/oppfolging",
    summary="List statutory sick-leave follow-up milestones",
    openapi_extra=KEY_READ,
)
async def list_sick_leave_followups(
    context: CurrentCompany,
    db: DbSession,
    as_of: Annotated[date | None, Query()] = None,
) -> SickLeaveFollowupListResponse:
    """Compute statutory Norwegian employer follow-up deadlines for active sick leaves.

    Groups contiguous ``egenmelding`` and ``sykemelding`` records (gap < 16
    calendar days) active on ``as_of`` (default today) and returns all five
    statutory milestones: day 16 employer-period end (folketrygdloven § 8-19),
    week 4 oppfølgingsplan (arbeidsmiljøloven § 4-6 (3)), week 7 dialogmøte 1
    (arbeidsmiljøloven § 4-6 (4)), week 26 dialogmøte 2 with NAV
    (folketrygdloven § 8-7 a), and week 52 sykepenger maksdato (folketrygdloven
    § 8-12). Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    ref_date = as_of if as_of is not None else oslo_today()
    cases = await service.get_sick_leave_followups(db, context.company, as_of=ref_date)

    overdue = sum(1 for case in cases for m in case.milestones if m.status == "forfalt")
    upcoming_7d = sum(1 for case in cases for m in case.milestones if m.status == "snart")

    return SickLeaveFollowupListResponse(
        company_id=context.company.id,
        as_of=ref_date,
        overdue_milestone_count=overdue,
        upcoming_within_7d_count=upcoming_7d,
        cases=[
            SickLeaveFollowupCaseResponse(
                employee_id=c.employee_id,
                employee_name=c.employee_name,
                fnr_masked=c.fnr_masked,
                latest_absence_id=c.latest_absence_id,
                kind=c.kind,
                status=c.status,
                degree_percent=c.degree_percent,
                first_absence_day=c.first_absence_day,
                current_end_date=c.current_end_date,
                days_sick=c.days_sick,
                employer_period_end=c.employer_period_end,
                requires_inntektsmelding=c.requires_inntektsmelding,
                has_nav_refund_claim=c.has_nav_refund_claim,
                next_milestone_code=c.next_milestone_code,
                next_milestone_due_date=c.next_milestone_due_date,
                milestones=[
                    FollowupMilestoneResponse(
                        code=m.code,
                        title=m.title,
                        legal_ref=m.legal_ref,
                        due_date=m.due_date,
                        days_until_due=m.days_until_due,
                        status=m.status,
                        action_hint=m.action_hint,
                    )
                    for m in c.milestones
                ],
            )
            for c in cases
        ],
    )
