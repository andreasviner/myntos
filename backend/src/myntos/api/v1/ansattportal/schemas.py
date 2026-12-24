"""Pydantic request and response schemas for the Ansattportal self-service API."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from myntos.domain.reise.models import ItemKind, TrackingSource
from myntos.domain.reise.rates import DiettType, RateScheme

# --- Schemas: Min lønn ------------------------------------------------------------------


class PortalEmploymentResponse(BaseModel):
    id: int
    arbeidsforhold_id: str
    employment_type: str
    start_date: date
    end_date: date | None
    occupation_code: str | None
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
    extra_tax_amount: Decimal | None = None
    extra_tax_min_percent: Decimal | None = None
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
    extra_forskuddstrekk: Decimal = Decimal("0.00")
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
    """One shift visible to an employee: zero hourly_cost_estimate or colleagues' shifts."""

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
    started_at: datetime | None = None
    ended_at: datetime | None = None
    odometer_start: Decimal | None = Field(default=None, ge=0)
    odometer_end: Decimal | None = Field(default=None, ge=0)
    tracking_source: TrackingSource = TrackingSource.MANUAL
    project_id: int | None = None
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
    """Employee's own travel/expense claim: zero GL accounts or voucher PKs."""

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
