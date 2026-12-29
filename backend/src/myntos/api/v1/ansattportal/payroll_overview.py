"""Min lønn (profile, payslips, sammenstilling) and Oversikt dashboard routes."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Path, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload

from myntos.amelding import service as amelding_service
from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
)
from myntos.api.files import file_response
from myntos.core.clock import as_utc, oslo_today
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.fravaer import service as fravaer_service
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.errors import PayslipNotFoundError
from myntos.domain.lonn.models import (
    EmployeeBenefit,
    EmployeeDeduction,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
)
from myntos.domain.reise.models import ClaimStatus, TravelClaim
from myntos.domain.timer import self_service as timer_self_service
from myntos.domain.vaktplan.models import WorkShift, WorkShiftStatus

from .helpers import _find_own_employee, _is_valid_pg_id, _require_own_employee, _shift_response
from .schemas import (
    PortalBenefitResponse,
    PortalDashboardResponse,
    PortalDeductionResponse,
    PortalEmploymentResponse,
    PortalPayslipListResponse,
    PortalPayslipSummaryResponse,
    PortalProfileResponse,
    PortalShiftResponse,
)

router = APIRouter()


# --- Routes: Min lønn -------------------------------------------------------------------


@router.get(
    "/companies/{company_id}/min-lonn/profil",
    summary="Read own employee self-service profile",
    openapi_extra=KEY_READ,
)
async def get_own_payroll_profile(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> PortalProfileResponse:
    """Read the signed-in user's own linked employee profile in Ansattportal.

    Strictly scoped to ``Employee.user_id == user.id`` on ``company_id``.
    Returns employment summary, strictly masked fødselsnummer (``fnr_masked``),
    skattekort status, payout bank account, and active recurring benefits
    (naturalytelser) and deductions (utleggstrekk / fagforening). Requires
    ``employee:self:read``; refuses with 404 ``employee_not_found`` if not
    linked. Keys need ``read``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_SELF_READ)
    emp = await _require_own_employee(db, company_id=context.company.id, user_id=user.id)
    active_benefits = list(
        await db.scalars(
            select(EmployeeBenefit)
            .where(
                EmployeeBenefit.company_id == context.company.id,
                EmployeeBenefit.employee_id == emp.id,
                EmployeeBenefit.active.is_(True),
            )
            .order_by(EmployeeBenefit.start_date.desc(), EmployeeBenefit.id)
        )
    )
    active_deductions = list(
        await db.scalars(
            select(EmployeeDeduction)
            .where(
                EmployeeDeduction.company_id == context.company.id,
                EmployeeDeduction.employee_id == emp.id,
                EmployeeDeduction.active.is_(True),
            )
            .order_by(EmployeeDeduction.start_date.desc(), EmployeeDeduction.id)
        )
    )
    return PortalProfileResponse(
        company_id=context.company.id,
        company_name=context.company.name,
        employee_id=emp.id,
        employee_number=emp.employee_number,
        full_name=emp.full_name,
        email=emp.email,
        fnr_masked=emp.fnr_masked,
        bank_account=emp.bank_account,
        skattekort_type=emp.skattekort_type,
        skattekort_year=emp.skattekort_year,
        skattekort_tabell=emp.skattekort_tabell,
        skattekort_prosent=emp.skattekort_prosent,
        skattekort_frikort_belop=emp.skattekort_frikort_belop,
        skattekort_frikort_brukt=emp.skattekort_frikort_brukt,
        skattekort_source=emp.skattekort_source,
        skattekort_fetched_at=(
            as_utc(emp.skattekort_fetched_at) if emp.skattekort_fetched_at is not None else None
        ),
        extra_tax_amount=emp.extra_tax_amount,
        extra_tax_min_percent=emp.extra_tax_min_percent,
        employments=[
            PortalEmploymentResponse(
                id=e.id,
                arbeidsforhold_id=e.arbeidsforhold_id,
                employment_type=e.employment_type,
                start_date=e.start_date,
                end_date=e.end_date,
                occupation_code=e.occupation_code,
                fte_percent=e.fte_percent,
                hours_per_week=e.hours_per_week,
                salary_type=e.salary_type,
                monthly_salary=e.monthly_salary,
                is_primary=e.is_primary,
            )
            for e in emp.employments
        ],
        benefits=[
            PortalBenefitResponse(
                id=b.id,
                benefit_kind=b.benefit_kind,
                description=b.description,
                monthly_taxable_value=lonn_service.effective_benefit_monthly_value(b),
                start_date=b.start_date,
                end_date=b.end_date,
            )
            for b in active_benefits
        ],
        deductions=[
            PortalDeductionResponse(
                id=d.id,
                deduction_kind=d.deduction_kind,
                creditor_name=d.creditor_name,
                monthly_amount=d.monthly_amount,
                percent_of_gross=d.percent_of_gross,
                total_debt_amount=d.total_debt_amount,
                deducted_so_far=d.deducted_so_far,
                remaining_debt=(
                    max(Decimal("0.00"), d.total_debt_amount - d.deducted_so_far)
                    if d.total_debt_amount is not None
                    else None
                ),
                start_date=d.start_date,
                end_date=d.end_date,
            )
            for d in active_deductions
        ],
    )


@router.get(
    "/companies/{company_id}/min-lonn/lonnsslipper",
    summary="List own posted payslips",
    openapi_extra=KEY_READ,
)
async def list_own_payslips(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> PortalPayslipListResponse:
    """List posted (``bokfort``) payslips belonging solely to the signed-in user's employee row.

    Draft and reversed runs are excluded. Also returns ``available_years``
    (sorted newest first) so the employee can download annual
    Sammenstillingsoppgave PDFs. Strictly scoped to ``Employee.user_id ==
    user.id``; never leaks other employees' salary data. Requires
    ``employee:self:read``; refuses with 404 ``employee_not_found`` if not
    linked. Keys need ``read``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_SELF_READ)
    emp = await _require_own_employee(db, company_id=context.company.id, user_id=user.id)
    rows = (
        await db.execute(
            select(PayrollRun, PayrollRunLine)
            .join(PayrollRunLine, PayrollRunLine.payroll_run_id == PayrollRun.id)
            .where(
                PayrollRun.company_id == context.company.id,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                PayrollRunLine.company_id == context.company.id,
                PayrollRunLine.employee_id == emp.id,
            )
            .order_by(PayrollRun.year.desc(), PayrollRun.month.desc(), PayrollRun.id.desc())
        )
    ).all()

    years = sorted({run.year for run, _ in rows}, reverse=True)
    payslips = [
        PortalPayslipSummaryResponse(
            run_id=run.id,
            line_id=ln.id,
            year=run.year,
            month=run.month,
            period=run.period,
            payday=run.payday,
            is_june_settlement=run.is_june_settlement,
            halv_skatt=run.halv_skatt,
            gross_salary=ln.gross_salary,
            taxable_benefits=ln.taxable_benefits,
            holiday_pay_payout=ln.holiday_pay_payout,
            forskuddstrekk=ln.forskuddstrekk,
            extra_forskuddstrekk=ln.extra_forskuddstrekk,
            garnishment_deduction=ln.garnishment_deduction,
            net_deduction=ln.net_deduction,
            net_pay=ln.net_pay,
            feriepenger_basis=ln.feriepenger_basis,
            feriepenger_accrued=ln.feriepenger_accrued,
            has_payslip_pdf=ln.payslip_storage_key is not None,
        )
        for run, ln in rows
    ]
    return PortalPayslipListResponse(
        company_id=context.company.id,
        employee_id=emp.id,
        employee_name=emp.full_name,
        available_years=years,
        payslips=payslips,
    )


@router.get(
    "/companies/{company_id}/min-lonn/lonnsslipper/{run_id}/pdf",
    summary="Download own payslip PDF",
    openapi_extra=KEY_READ,
)
async def download_own_payslip_pdf(
    run_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> Response:
    """Download the signed-in employee's own payslip PDF for posted payroll run ``run_id``.

    Complies with arbeidsmiljøloven § 14-15 (5) and Norwegian GDPR (zero ``fnr``
    printed, unencrypted). Requires ``employee:self:read``; refuses with 404
    ``payslip_not_found`` if ``run_id`` does not belong to this company, is not
    posted, or has no line for the signed-in user's linked employee. Keys need
    ``read``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_SELF_READ)
    emp = await _require_own_employee(db, company_id=context.company.id, user_id=user.id)
    if not _is_valid_pg_id(run_id):
        raise PayslipNotFoundError("finner ikke lønnsslippen")
    line = await db.scalar(
        select(PayrollRunLine)
        .join(PayrollRun, PayrollRun.id == PayrollRunLine.payroll_run_id)
        .where(
            PayrollRun.company_id == context.company.id,
            PayrollRun.id == run_id,
            PayrollRun.status == PayrollRunStatus.BOKFORT.value,
            PayrollRunLine.company_id == context.company.id,
            PayrollRunLine.employee_id == emp.id,
        )
    )
    if line is None:
        raise PayslipNotFoundError("finner ikke lønnsslippen")

    pdf_bytes, filename = await lonn_service.get_payslip_pdf(
        db,
        storage,
        company=context.company,
        payroll_run_id=run_id,
        payroll_line_id=line.id,
    )
    return file_response(
        pdf_bytes,
        media_type=PDF_CONTENT_TYPE,
        filename=filename,
        disposition="attachment",
        fallback="lonnsslipp.pdf",
        extra_headers={"Cache-Control": "private, no-store"},
    )


@router.get(
    "/companies/{company_id}/min-lonn/sammenstilling/{year}/pdf",
    summary="Download own annual Sammenstillingsoppgave PDF",
    openapi_extra=KEY_READ,
)
async def download_own_sammenstilling_pdf(
    year: Annotated[int, Path(ge=2020, le=2100)],
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> Response:
    """Download the signed-in employee's own annual Sammenstillingsoppgave PDF for ``year``.

    Complies with skatteforvaltningsloven § 7-12 (statutory deadline 1 February)
    and Norwegian GDPR (never prints ``fnr``). Requires ``employee:self:read``.
    Refusals: 404 ``employee_not_found``; 422 ``invalid_amelding_data``. Keys
    need ``read``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_SELF_READ)
    emp = await _require_own_employee(db, company_id=context.company.id, user_id=user.id)
    pdf_bytes, filename = await amelding_service.render_sammenstilling_for_employee(
        db,
        company=context.company,
        year=year,
        employee_id=emp.id,
    )
    return file_response(
        pdf_bytes,
        media_type=PDF_CONTENT_TYPE,
        filename=filename,
        disposition="attachment",
        fallback="sammenstilling.pdf",
        extra_headers={"Cache-Control": "private, no-store"},
    )


# --- Routes: Ansattportal Oversikt ------------------------------------------------------


@router.get(
    "/companies/{company_id}/ansatt/oversikt",
    summary="Get employee self-service dashboard overview",
    openapi_extra=KEY_READ,
)
async def get_ansatt_oversikt(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> PortalDashboardResponse:
    """Return a unified personal overview for ``ansatt.myntos.no``.

    Combines current week's logged hours, flexitime balance, next 5 upcoming
    shifts, count of open shifts, remaining vacation days for the current year,
    latest posted payslip summary, and open expense claims, strictly for the
    signed-in user with zero books or colleague data. Works cleanly even when
    the user is not yet linked to a payroll ``Employee`` row. Requires
    ``employee:self:read``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_SELF_READ)
    today = oslo_today()
    emp = await _find_own_employee(db, company_id=context.company.id, user_id=user.id)
    emp_id = emp.id if emp is not None else None

    weekly = await timer_self_service.get_self_weekly_timesheet(
        db, company=context.company, user=user, week_date=today
    )

    upcoming_shifts: list[PortalShiftResponse] = []
    open_shifts_count = 0
    vacation_remaining: Decimal | None = None
    latest_payslip: PortalPayslipSummaryResponse | None = None

    if emp is not None:
        end_horizon = today + timedelta(days=28)
        own_shifts = list(
            await db.scalars(
                select(WorkShift)
                .options(selectinload(WorkShift.dimension_value))
                .where(
                    WorkShift.company_id == context.company.id,
                    WorkShift.employee_id == emp.id,
                    WorkShift.shift_date >= today,
                    WorkShift.shift_date <= end_horizon,
                    WorkShift.status.in_(
                        (WorkShiftStatus.PUBLISERT.value, WorkShiftStatus.BYTTE_ONSKET.value)
                    ),
                )
                .order_by(WorkShift.shift_date.asc(), WorkShift.start_time.asc())
                .limit(5)
            )
        )
        upcoming_shifts = [_shift_response(s, own_emp_id=emp.id) for s in own_shifts]

        open_shifts_count = int(
            await db.scalar(
                select(func.count(WorkShift.id)).where(
                    WorkShift.company_id == context.company.id,
                    WorkShift.employee_id.is_(None),
                    WorkShift.shift_date >= today,
                    WorkShift.shift_date <= end_horizon,
                    WorkShift.status == WorkShiftStatus.PUBLISERT.value,
                )
            )
            or 0
        )

        balances = await fravaer_service.get_vacation_balances(db, context.company, today.year)
        own_bal = next((b for b in balances if b.employee_id == emp.id), None)
        if own_bal is not None:
            vacation_remaining = own_bal.remaining_days

        latest_row = (
            await db.execute(
                select(PayrollRun, PayrollRunLine)
                .join(PayrollRunLine, PayrollRunLine.payroll_run_id == PayrollRun.id)
                .where(
                    PayrollRun.company_id == context.company.id,
                    PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                    PayrollRunLine.company_id == context.company.id,
                    PayrollRunLine.employee_id == emp.id,
                )
                .order_by(PayrollRun.year.desc(), PayrollRun.month.desc(), PayrollRun.id.desc())
                .limit(1)
            )
        ).first()
        if latest_row is not None:
            run, ln = latest_row
            latest_payslip = PortalPayslipSummaryResponse(
                run_id=run.id,
                line_id=ln.id,
                year=run.year,
                month=run.month,
                period=run.period,
                payday=run.payday,
                is_june_settlement=run.is_june_settlement,
                halv_skatt=run.halv_skatt,
                gross_salary=ln.gross_salary,
                taxable_benefits=ln.taxable_benefits,
                holiday_pay_payout=ln.holiday_pay_payout,
                forskuddstrekk=ln.forskuddstrekk,
                extra_forskuddstrekk=ln.extra_forskuddstrekk,
                garnishment_deduction=ln.garnishment_deduction,
                net_deduction=ln.net_deduction,
                net_pay=ln.net_pay,
                feriepenger_basis=ln.feriepenger_basis,
                feriepenger_accrued=ln.feriepenger_accrued,
                has_payslip_pdf=ln.payslip_storage_key is not None,
            )

    claim_owner = (
        or_(
            TravelClaim.employee_id == emp_id,
            TravelClaim.employee_id.is_(None) & (TravelClaim.created_by_user_id == user.id),
        )
        if emp_id is not None
        else (TravelClaim.employee_id.is_(None) & (TravelClaim.created_by_user_id == user.id))
    )
    open_claims_count = int(
        await db.scalar(
            select(func.count(TravelClaim.id)).where(
                TravelClaim.company_id == context.company.id,
                claim_owner,
                TravelClaim.status.in_(
                    (
                        ClaimStatus.UTKAST.value,
                        ClaimStatus.GODKJENT.value,
                        ClaimStatus.BOKFORT.value,
                    )
                ),
            )
        )
        or 0
    )

    return PortalDashboardResponse(
        company_id=context.company.id,
        company_name=context.company.name,
        user_name=emp.full_name if emp is not None else user.full_name,
        has_employee_profile=emp is not None,
        current_week_hours=weekly.total_worked_hours,
        flexitime_balance_hours=weekly.flexitime_balance_hours,
        upcoming_shifts=upcoming_shifts,
        open_shifts_count=open_shifts_count,
        vacation_remaining_days=vacation_remaining,
        latest_payslip=latest_payslip,
        open_claims_count=open_claims_count,
        ki_enabled=bool(context.company.ki_enabled),
    )
