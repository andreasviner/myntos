"""Employee Self-Service Portal (Ansattportal — ``ansatt.myntos.no``) endpoints.

Every route is strictly scoped to the signed-in user's OWN linked ``Employee``
record (``Employee.user_id == user.id`` AND ``Employee.company_id == company.id``)
and/or ``created_by_user_id == user.id``. Zero accounting, ledger, colleague
salary, or other-employee data ever leaves these endpoints.

Covers all five self-service areas of ``ansatt.myntos.no``:
1. **Min lønn**: own profile (masked fnr, skattekort, employments, benefits,
   deductions), posted payslip PDFs, and annual Sammenstillingsoppgave PDFs.
2. **Oversikt**: unified dashboard snapshot (shifts, vacation days remaining,
   latest payslip, open expense claims, current week's logged hours).
3. **Vaktplan**: own published shifts + open/unassigned published shifts,
   claiming open shifts, and requesting shift swaps (never staffing costs or
   colleagues' shifts).
4. **Ferie og fravær**: own annual vacation balance, own absence records,
   submitting vacation/egenmelding/avspasering requests, and cancelling pending
   requests.
5. **Utlegg og reise**: statutory rates, listing/creating/deleting own draft
   expense & travel claims, attaching receipts to booked own claims, and
   reading receipt photos/PDFs via Løynd OCR (zero books data).

GDPR boundaries:
- Employee ``fnr`` is NEVER returned in plaintext (only ``fnr_masked``).
- Payslip and Sammenstillingsoppgave PDFs NEVER print ``fnr`` and are NEVER
  password-protected with ``fnr``.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, File, Path, Query, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.amelding import service as amelding_service
from myntos.api.deps import (
    KEY_PREVIEW,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_write,
)
from myntos.api.files import file_response
from myntos.core.clock import as_utc, utc_now
from myntos.domain.bilag import derived
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.models import PDF_CONTENT_TYPE, READ_AS
from myntos.domain.fravaer import service as fravaer_service
from myntos.domain.fravaer.errors import AbsenceNotFoundError, AbsenceStateError
from myntos.domain.fravaer.models import AbsenceKind, AbsenceRecord, AbsenceStatus
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ki.errors import KiModelUnavailableError, KiTurnedOffError
from myntos.domain.ledger.models import DimensionValue
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.errors import EmployeeNotFoundError, PayslipNotFoundError
from myntos.domain.lonn.models import (
    Employee,
    EmployeeBenefit,
    EmployeeDeduction,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
)
from myntos.domain.reise import rates as reise_rates
from myntos.domain.reise import service as reise_service
from myntos.domain.reise.errors import ClaimNotDeletableError, TravelClaimNotFoundError
from myntos.domain.reise.models import ClaimStatus, ClaimType, ItemKind, TravelClaim
from myntos.domain.reise.rates import DiettType, RateScheme
from myntos.domain.timer import self_service as timer_self_service
from myntos.domain.vaktplan import service as vaktplan_service
from myntos.domain.vaktplan.errors import ShiftStateError, WorkShiftNotFoundError
from myntos.domain.vaktplan.models import ShiftSwapRequest, WorkShift, WorkShiftStatus
from myntos.integrations import loynd

router = APIRouter(tags=["ansattportal"])
_OSLO = ZoneInfo("Europe/Oslo")


def _today_oslo() -> date:
    return utc_now().astimezone(_OSLO).date()


# --- Schemas: Min lønn ------------------------------------------------------------------


class PortalEmploymentResponse(BaseModel):
    id: int
    arbeidsforhold_id: str
    employment_type: str
    start_date: date
    end_date: date | None
    occupation_code: str
    fte_percent: Decimal
    hours_per_week: Decimal
    salary_type: str
    monthly_salary: Decimal
    is_primary: bool


class PortalBenefitResponse(BaseModel):
    id: int
    benefit_kind: str
    description: str
    monthly_taxable_value: Decimal
    start_date: date
    end_date: date | None


class PortalDeductionResponse(BaseModel):
    id: int
    deduction_kind: str
    creditor_name: str
    monthly_amount: Decimal | None
    percent_of_gross: Decimal | None
    total_debt_amount: Decimal | None
    deducted_so_far: Decimal
    remaining_debt: Decimal | None
    start_date: date
    end_date: date | None


class PortalProfileResponse(BaseModel):
    company_id: int
    company_name: str
    employee_id: int
    employee_number: str | None
    full_name: str
    email: str | None
    fnr_masked: str
    bank_account: str | None
    skattekort_type: str
    skattekort_year: int | None
    skattekort_tabell: str | None
    skattekort_prosent: Decimal | None
    skattekort_frikort_belop: Decimal | None
    skattekort_frikort_brukt: Decimal
    skattekort_source: str | None
    skattekort_fetched_at: datetime | None
    employments: list[PortalEmploymentResponse]
    benefits: list[PortalBenefitResponse]
    deductions: list[PortalDeductionResponse]


class PortalPayslipSummaryResponse(BaseModel):
    run_id: int
    line_id: int
    year: int
    month: int
    period: str
    payday: date
    is_june_settlement: bool
    halv_skatt: bool
    gross_salary: Decimal
    taxable_benefits: Decimal
    holiday_pay_payout: Decimal
    forskuddstrekk: Decimal
    garnishment_deduction: Decimal
    net_deduction: Decimal
    net_pay: Decimal
    feriepenger_basis: Decimal
    feriepenger_accrued: Decimal
    has_payslip_pdf: bool


class PortalPayslipListResponse(BaseModel):
    company_id: int
    employee_id: int
    employee_name: str
    available_years: list[int]
    payslips: list[PortalPayslipSummaryResponse]


# --- Schemas: Vakter, Ferie, Utlegg & Oversikt ------------------------------------------


class PortalShiftResponse(BaseModel):
    """One shift visible to an employee — zero hourly_cost_estimate or colleagues' shifts."""

    id: int
    company_id: int
    shift_date: date
    start_time: str
    end_time: str
    break_minutes: int
    planned_hours: Decimal
    role_label: str
    department_label: str | None
    status: str
    is_open: bool
    is_mine: bool
    notes: str | None


class PortalShiftListResponse(BaseModel):
    company_id: int
    date_from: date
    date_to: date
    has_employee_profile: bool
    my_shifts: list[PortalShiftResponse]
    open_shifts: list[PortalShiftResponse]


class PortalShiftSwapResponse(BaseModel):
    id: int
    company_id: int
    shift_id: int
    shift_date: date
    start_time: str
    end_time: str
    role_label: str
    status: str
    reason: str | None
    decided_at: datetime | None
    created_at: datetime


class RequestShiftSwapPayload(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class PortalVacationBalanceResponse(BaseModel):
    year: int
    statutory_days: int
    extra_days: int
    entitled_days: int
    transferred_days: int
    total_available_days: Decimal
    used_days: Decimal
    planned_days: Decimal
    remaining_days: Decimal


class PortalAbsenceResponse(BaseModel):
    id: int
    company_id: int
    kind: str
    status: str
    start_date: date
    end_date: date
    workdays: Decimal
    degree_percent: Decimal
    notes: str | None
    rejection_reason: str | None
    created_at: datetime


class PortalFerieOverviewResponse(BaseModel):
    company_id: int
    year: int
    has_employee_profile: bool
    balance: PortalVacationBalanceResponse | None
    absences: list[PortalAbsenceResponse]


class CreateSelfAbsenceRequest(BaseModel):
    kind: Literal["ferie", "egenmelding", "avspasering", "omsorgsdager", "ulonnet_permisjon"]
    start_date: date
    end_date: date
    degree_percent: Decimal = Field(default=Decimal("100.00"), gt=0, le=100)
    notes: str | None = Field(default=None, max_length=1000)


class PortalDiettRateResponse(BaseModel):
    code: str
    label: str
    tax_free: Decimal
    statens: Decimal


class PortalTravelRatesResponse(BaseModel):
    company_id: int
    year: int
    provisional: bool
    km_tax_free: Decimal
    km_statens: Decimal
    km_passenger_supplement: Decimal
    km_trailer_supplement: Decimal
    km_off_road_supplement: Decimal
    nattillegg_ulegitimert: Decimal
    diett: list[PortalDiettRateResponse]


class PortalClaimItemInput(BaseModel):
    item_kind: ItemKind
    occurred_on: date
    description: str = Field(default="", max_length=255)
    from_place: str | None = Field(default=None, max_length=255)
    to_place: str | None = Field(default=None, max_length=255)
    vehicle_reg: str | None = Field(default=None, max_length=32)
    km: Decimal | None = Field(default=None, gt=0)
    passengers: int = Field(default=0, ge=0, le=20)
    trailer: bool = False
    off_road: bool = False
    diett_type: DiettType | None = None
    country_code: str | None = Field(default=None, max_length=64)
    quantity: int = Field(default=1, ge=1, le=365)
    breakfast_covered: bool = False
    lunch_covered: bool = False
    dinner_covered: bool = False
    gross_amount: Decimal | None = Field(default=None, gt=0)
    currency: str = Field(default="NOK", min_length=3, max_length=3)
    foreign_amount: Decimal | None = Field(default=None, gt=0)


class CreateSelfClaimRequest(BaseModel):
    claim_type: Literal["utlegg", "reiseregning"] = "utlegg"
    title: str = Field(min_length=1, max_length=255)
    purpose: str | None = Field(default=None, max_length=500)
    departure_at: datetime | None = None
    return_at: datetime | None = None
    destination: str | None = Field(default=None, max_length=255)
    rate_scheme: RateScheme = RateScheme.SKATTEETATEN_TREKKFRI
    items: list[PortalClaimItemInput] = Field(min_length=1, max_length=100)


class PortalClaimItemResponse(BaseModel):
    id: int
    line_no: int
    item_kind: str
    occurred_on: date
    description: str
    from_place: str | None
    to_place: str | None
    km: Decimal | None
    diett_type: str | None
    quantity: int
    gross_amount: Decimal
    currency: str
    foreign_amount: Decimal | None
    tax_free_amount: Decimal
    taxable_amount: Decimal


class PortalClaimAttachmentResponse(BaseModel):
    id: int
    filename: str
    content_type: str
    byte_size: int


class PortalClaimResponse(BaseModel):
    """Employee's own travel/expense claim — zero GL accounts or voucher PKs."""

    id: int
    company_id: int
    claim_number: int
    claim_type: str
    status: str
    title: str
    purpose: str | None
    departure_at: datetime | None
    return_at: datetime | None
    destination: str | None
    total_amount: Decimal
    tax_free_amount: Decimal
    taxable_amount: Decimal
    can_delete: bool
    can_attach_receipt: bool
    created_at: datetime
    items: list[PortalClaimItemResponse]
    attachments: list[PortalClaimAttachmentResponse]


class PortalReadReceiptResponse(BaseModel):
    text: str
    empty: bool


class PortalDashboardResponse(BaseModel):
    company_id: int
    company_name: str
    user_name: str
    has_employee_profile: bool
    current_week_hours: Decimal
    flexitime_balance_hours: Decimal
    upcoming_shifts: list[PortalShiftResponse]
    open_shifts_count: int
    vacation_remaining_days: Decimal | None
    latest_payslip: PortalPayslipSummaryResponse | None
    open_claims_count: int
    ki_enabled: bool


# --- Internal helpers -------------------------------------------------------------------


async def _find_own_employee(db: AsyncSession, *, company_id: int, user_id: int) -> Employee | None:
    emp: Employee | None = await db.scalar(
        select(Employee)
        .options(selectinload(Employee.employments))
        .where(
            Employee.company_id == company_id,
            Employee.user_id == user_id,
        )
    )
    return emp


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


def _claim_response(view: reise_service.ClaimView) -> PortalClaimResponse:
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
        can_delete=view.status is ClaimStatus.UTKAST,
        can_attach_receipt=view.transaction_id is not None,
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
        skattekort_fetched_at=emp.skattekort_fetched_at,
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
                monthly_taxable_value=b.monthly_taxable_value,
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
    latest posted payslip summary, and open expense claims — strictly for the
    signed-in user with zero books or colleague data. Works cleanly even when
    the user is not yet linked to a payroll ``Employee`` row. Requires
    ``employee:self:read``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_SELF_READ)
    today = _today_oslo()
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
    today = _today_oslo()
    date_from = fra if fra is not None else (today - timedelta(days=today.weekday()))
    date_to = til if til is not None else (date_from + timedelta(days=27))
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
    shift = await db.scalar(
        select(WorkShift)
        .options(selectinload(WorkShift.dimension_value))
        .where(
            WorkShift.id == shift_id,
            WorkShift.company_id == context.company.id,
        )
    )
    if shift is None or shift.employee_id is not None:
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
    await db.refresh(shift)
    return _shift_response(shift, own_emp_id=emp.id)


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
    shift = await db.scalar(
        select(WorkShift).where(
            WorkShift.id == shift_id,
            WorkShift.company_id == context.company.id,
            WorkShift.employee_id == emp.id,
        )
    )
    if shift is None:
        raise WorkShiftNotFoundError("finner ikke vakten din")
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
    year = aar if aar is not None else _today_oslo().year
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
    rec = await db.scalar(
        select(AbsenceRecord).where(
            AbsenceRecord.id == absence_id,
            AbsenceRecord.company_id == context.company.id,
            AbsenceRecord.employee_id == emp.id,
        )
    )
    if rec is None:
        raise AbsenceNotFoundError("finner ikke fraværssøknaden din")
    if rec.status not in (AbsenceStatus.SOKT.value, AbsenceStatus.UTKAST.value):
        raise AbsenceStateError("bare ubehandlede søknader kan trekkes tilbake")
    await fravaer_service.delete_absence(db, company=context.company, absence_id=rec.id)


# --- Routes: Utlegg & reise (Own Expense & Travel Claims) -------------------------------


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
    year = aar if aar is not None else _today_oslo().year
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
    return [_claim_response(view) for view in views]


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
    emp = await _find_own_employee(db, company_id=context.company.id, user_id=user.id)
    emp_id = emp.id if emp is not None else None
    claim = await reise_service.get_claim_row(db, company=context.company, claim_id=claim_id)
    if not _is_own_claim(claim, user_id=user.id, own_emp_id=emp_id):
        raise TravelClaimNotFoundError("finner ikke utlegget eller reiseregningen")
    if claim.status != ClaimStatus.UTKAST.value:
        raise ClaimNotDeletableError("bare utkast kan slettes av innsender")
    await reise_service.delete_claim(db, company=context.company, claim_id=claim.id)


@router.post(
    "/companies/{company_id}/ansatt/utlegg/{claim_id}/vedlegg",
    status_code=status.HTTP_201_CREATED,
    summary="Attach receipt to own booked expense or travel claim",
    openapi_extra=key_write("legge ved kvittering på eget utlegg"),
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
    emp = await _find_own_employee(db, company_id=context.company.id, user_id=user.id)
    emp_id = emp.id if emp is not None else None
    claim = await reise_service.get_claim_row(db, company=context.company, claim_id=claim_id)
    if not _is_own_claim(claim, user_id=user.id, own_emp_id=emp_id):
        raise TravelClaimNotFoundError("finner ikke utlegget eller reiseregningen")
    content = await file.read()
    attachment = await reise_service.attach_receipt(
        db,
        storage,
        company=context.company,
        claim_id=claim.id,
        content=content,
        filename=file.filename or "kvittering",
        uploaded_by_user_id=user.id,
    )
    return PortalClaimAttachmentResponse(
        id=attachment.id,
        filename=attachment.filename,
        content_type=attachment.content_type,
        byte_size=attachment.byte_size,
    )


@router.post(
    "/companies/{company_id}/ansatt/utlegg/les-kvittering",
    summary="Read receipt photo or PDF with Løynd OCR for own utlegg form",
    openapi_extra=KEY_PREVIEW,
)
async def read_own_receipt(
    context: CurrentCompany,
    file: Annotated[UploadFile, File()],
) -> PortalReadReceiptResponse:
    """Extract plain text from an uploaded receipt image or PDF using Løynd OCR.

    Stores nothing and reads ZERO accounting data — helps an employee fill in
    their own utlegg / reiseregning form on ``ansatt.myntos.no``. Requires
    ``employee:ki`` and ``company.ki_enabled=true``. Refusals: 409
    ``ki_turned_off``; 502 ``ki_model_unavailable``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_KI)
    if not context.company.ki_enabled:
        raise KiTurnedOffError("KI er slått av for dette selskapet.")
    content = await file.read()
    content_type = bilag_service.validate_document(content)
    filename = file.filename or ""
    if content_type in READ_AS:
        try:
            content = await derived.reading_copy(content)
        except derived.DerivationError as error:
            raise KiModelUnavailableError(
                "Bildet kunne ikke leses. Prøv et annet format."
            ) from error
        stem = filename.rsplit(".", maxsplit=1)[0] if "." in filename else filename
        filename, content_type = f"{stem or 'kvittering'}.jpg", READ_AS[content_type]
    try:
        document = await loynd.extract_file(
            content=content, filename=filename, content_type=content_type
        )
    except loynd.LoyndError as error:
        raise KiModelUnavailableError(
            "Vi fikk ikke lest filen nå. Skriv det inn selv, eller prøv igjen."
        ) from error
    return PortalReadReceiptResponse(text=document.text.strip(), empty=document.empty)
