"""Vacation, sick leave, absence management (ferie og fravær) & NAV Inntektsmelding endpoints.

Covers Norwegian HR and payroll compliance rules:
- **Ferieloven §§ 5 & 7:** Annual vacation balances per employee (25 statutory
  days; 31 days from the calendar year an employee turns 60) with up to 12
  carryover days (overført ferie) and custom extra days.
- **Public holiday calendar:** Automatic Norwegian workday counting excluding
  weekends and all 12 official public holidays (:mod:`myntos.core.holidays`).
- **Folketrygdloven § 8-19:** Automatic 16-calendar-day employer period
  (arbeidsgiverperiode) across contiguous sick leaves, tracking ``nav_period_days``
  eligible for NAV sykepenger refund and offering 1-click ``NavRefundClaim``
  booking in journal ``LONN`` (``1579 / 5800|5820 + 2770 / 5400``).
- **Arbeidsmiljøloven § 4-6 & folketrygdloven §§ 8-7 a / 8-12:** Statutory
  sick-leave follow-up calendar (day 16 employer-period end, week 4
  oppfølgingsplan, week 7 dialogmøte 1, week 26 dialogmøte 2, week 52 maksdato).
- **Folketrygdloven § 8-28:** NAV Inntektsmelding draft generator deriving
  monthly income from the last 3 calendar months' posted payroll runs (falling
  back to ``Employment.monthly_salary`` when fewer than 3 posted runs exist),
  exportable as NAV Inntektsmelding v1 XML and GDPR-safe A4 summary PDF.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_post,
    key_send,
    key_write,
)
from myntos.api.files import file_response
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.fravaer import nav_sync, service
from myntos.domain.fravaer.models import (
    AbsenceRecord,
    InntektsmeldingDraft,
    NavForespoersel,
    NavSykmelding,
)
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn.feriepenger import six_g_cap_on

router = APIRouter(tags=["fravaer"])


# --- Schemas: Vacation balances & entitlements ----------------------------------------


class VacationBalanceResponse(BaseModel):
    company_id: int
    employee_id: int
    employee_name: str
    employee_number: str | None
    fnr_masked: str
    birth_date: date | None
    is_age_60_plus: bool
    year: int
    statutory_days: int
    extra_days: int
    entitled_days: int
    transferred_days: int
    total_available_days: Decimal
    used_days: Decimal
    planned_days: Decimal
    remaining_days: Decimal
    has_custom_entitlement: bool


class VacationBalanceListResponse(BaseModel):
    company_id: int
    year: int
    total_entitled_days: int
    total_transferred_days: int
    total_used_days: Decimal
    total_planned_days: Decimal
    total_remaining_days: Decimal
    balances: list[VacationBalanceResponse]


class UpsertVacationEntitlementRequest(BaseModel):
    employee_id: int
    year: int = Field(ge=2000, le=2150)
    statutory_days: int | None = Field(default=None, ge=0, le=60)
    transferred_days: int = Field(default=0, ge=0, le=12)
    extra_days: int = Field(default=0, ge=0, le=60)


# --- Schemas: Absence records ---------------------------------------------------------


class AbsenceRecordResponse(BaseModel):
    company_id: int
    id: int
    employee_id: int
    employee_name: str
    fnr_masked: str
    kind: str
    status: str
    start_date: date
    end_date: date
    calendar_days: int
    workdays: Decimal
    degree_percent: Decimal
    employer_period_days: int
    nav_period_days: int
    notes: str | None
    requested_by_user_id: int | None
    approved_by_user_id: int | None
    approved_at: datetime | None
    rejection_reason: str | None
    nav_refund_claim_id: int | None
    created_at: datetime


class AbsenceListResponse(BaseModel):
    company_id: int
    pending_count: int
    active_sick_count: int
    items: list[AbsenceRecordResponse]


class CreateAbsenceRequest(BaseModel):
    employee_id: int
    kind: str = Field(max_length=24)
    start_date: date
    end_date: date
    status: str = Field(default="sokt", max_length=16)
    workdays: Decimal | None = None
    degree_percent: Decimal = Field(default=Decimal("100.00"))
    notes: str | None = Field(default=None, max_length=1000)


class UpdateAbsenceRequest(BaseModel):
    kind: str | None = Field(default=None, max_length=24)
    start_date: date | None = None
    end_date: date | None = None
    workdays: Decimal | None = None
    recalculate_workdays: bool = False
    degree_percent: Decimal | None = None
    notes: str | None = Field(default=None, max_length=1000)
    clear_notes: bool = False
    status: str | None = Field(default=None, max_length=16)


class RejectAbsenceRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class CreateNavRefundFromAbsenceRequest(BaseModel):
    refund_amount: Decimal | None = None
    feriepenger_refund_amount: Decimal = Decimal("0.00")
    booked_date: date | None = None
    reference: str | None = Field(default=None, max_length=128)
    note: str | None = Field(default=None, max_length=500)


class AbsenceNavRefundResponse(BaseModel):
    company_id: int
    absence: AbsenceRecordResponse
    nav_refund_claim_id: int
    kind: str
    period_from: date
    period_to: date
    booked_date: date
    refund_amount: Decimal
    feriepenger_refund_amount: Decimal
    total_refund_amount: Decimal
    aga_refund_amount: Decimal
    accrual_voucher_id: int | None
    status: str


# --- Schemas: Statutory sick-leave follow-ups -----------------------------------------


class FollowupMilestoneResponse(BaseModel):
    code: str
    title: str
    legal_ref: str
    due_date: date
    days_until_due: int
    status: str
    action_hint: str


class SickLeaveFollowupCaseResponse(BaseModel):
    employee_id: int
    employee_name: str
    fnr_masked: str
    latest_absence_id: int
    kind: str
    status: str
    degree_percent: Decimal
    first_absence_day: date
    current_end_date: date
    days_sick: int
    employer_period_end: date
    requires_inntektsmelding: bool
    has_nav_refund_claim: bool
    next_milestone_code: str | None
    next_milestone_due_date: date | None
    milestones: list[FollowupMilestoneResponse]


class SickLeaveFollowupListResponse(BaseModel):
    company_id: int
    as_of: date
    overdue_milestone_count: int
    upcoming_within_7d_count: int
    cases: list[SickLeaveFollowupCaseResponse]


# --- Schemas: NAV Inntektsmelding drafts & live NAV LPS -------------------------------


class NavEndringAarsakItem(BaseModel):
    aarsak: str = Field(min_length=1, max_length=64)
    fom: date | None = None
    tom: date | None = None
    gjelder_fra: date | None = None
    ble_kjent_fra: date | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"aarsak": self.aarsak}
        if self.fom is not None:
            out["fom"] = self.fom.isoformat()
        if self.tom is not None:
            out["tom"] = self.tom.isoformat()
        if self.gjelder_fra is not None:
            out["gjelder_fra"] = self.gjelder_fra.isoformat()
        if self.ble_kjent_fra is not None:
            out["ble_kjent_fra"] = self.ble_kjent_fra.isoformat()
        return out


class NavNaturalytelseItem(BaseModel):
    naturalytelse: str = Field(min_length=1, max_length=64)
    beloep_per_maaned: Decimal = Field(ge=ZERO)
    bortfaller_fra: date
    bortfaller_til: date | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "naturalytelse": self.naturalytelse,
            "beloep_per_maaned": f"{quantize_money(self.beloep_per_maaned):.2f}",
            "bortfaller_fra": self.bortfaller_fra.isoformat(),
        }
        if self.bortfaller_til is not None:
            out["bortfaller_til"] = self.bortfaller_til.isoformat()
        return out


class NavRefusjonEndringItem(BaseModel):
    beloep_per_maaned: Decimal = Field(ge=ZERO)
    startdato: date

    def to_dict(self) -> dict[str, Any]:
        return {
            "beloep_per_maaned": f"{quantize_money(self.beloep_per_maaned):.2f}",
            "startdato": self.startdato.isoformat(),
        }


class NavDatePeriodItem(BaseModel):
    fom: date
    tom: date

    def to_dict(self) -> dict[str, str]:
        return {"fom": self.fom.isoformat(), "tom": self.tom.isoformat()}


class NavPartialDayItem(BaseModel):
    dato: date
    timer: Decimal = Field(gt=ZERO, le=Decimal("24.00"))

    def to_dict(self) -> dict[str, Any]:
        return {"dato": self.dato.isoformat(), "timer": f"{quantize_money(self.timer):.2f}"}


class NavOmsorgspengerInfoInput(BaseModel):
    har_utbetalt_pliktige_dager: bool = True
    fravaer_hele_dagen_perioder: list[NavDatePeriodItem] = Field(default_factory=list)
    fravaer_deler_av_dager: list[NavPartialDayItem] = Field(default_factory=list)
    trukket_perioder: list[NavDatePeriodItem] = Field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "har_utbetalt_pliktige_dager": self.har_utbetalt_pliktige_dager,
            "fravaer_hele_dagen_perioder": [p.to_dict() for p in self.fravaer_hele_dagen_perioder],
            "fravaer_deler_av_dager": [d.to_dict() for d in self.fravaer_deler_av_dager],
            "trukket_perioder": [p.to_dict() for p in self.trukket_perioder],
        }


class InntektsmeldingDraftResponse(BaseModel):
    company_id: int
    id: int
    employee_id: int
    employee_name: str
    fnr_masked: str
    absence_record_id: int | None
    ytelse: str
    first_absence_day: date
    employer_period_start: date | None
    employer_period_end: date | None
    calculated_monthly_income: Decimal
    overridden_monthly_income: Decimal | None
    effective_monthly_income: Decimal
    monthly_6g_cap: Decimal
    income_basis_note: str | None
    employer_requests_refund: bool
    refund_amount_monthly: Decimal
    naturalytelser_dropped_monthly: Decimal
    status: str
    nav_forespoersel_id: str | None = None
    nav_innsending_id: str | None = None
    nav_ytelse_api: str | None = None
    nav_status: str | None = None
    nav_error_code: str | None = None
    nav_error_message: str | None = None
    contact_name: str | None = None
    contact_phone: str | None = None
    aarsak_innsending: str = "Ny"
    endring_aarsaker: list[dict[str, Any]] = Field(default_factory=list)
    naturalytelser: list[dict[str, Any]] = Field(default_factory=list)
    refusjon_endringer: list[dict[str, Any]] = Field(default_factory=list)
    submitted_to_nav_at: datetime | None = None
    submitted_by_user_id: int | None = None
    nav_status_checked_at: datetime | None = None
    nav_ainntekt_avg: Decimal | None = None
    created_at: datetime


class InntektsmeldingListResponse(BaseModel):
    company_id: int
    items: list[InntektsmeldingDraftResponse]


class CreateInntektsmeldingRequest(BaseModel):
    employee_id: int
    absence_record_id: int | None = None
    ytelse: str = Field(default="sykepenger", max_length=32)
    first_absence_day: date | None = None
    employer_period_start: date | None = None
    employer_period_end: date | None = None
    overridden_monthly_income: Decimal | None = None
    employer_requests_refund: bool = True
    refund_amount_monthly: Decimal | None = None
    naturalytelser_dropped_monthly: Decimal = Decimal("0.00")
    nav_forespoersel_id: str | None = Field(default=None, max_length=64)
    contact_name: str | None = Field(default=None, max_length=120)
    contact_phone: str | None = Field(default=None, max_length=32)
    aarsak_innsending: str = Field(default="Ny", max_length=16)
    endring_aarsaker: list[NavEndringAarsakItem] | None = None
    naturalytelser: list[NavNaturalytelseItem] | None = None
    refusjon_endringer: list[NavRefusjonEndringItem] | None = None


class UpdateInntektsmeldingRequest(BaseModel):
    employer_period_start: date | None = None
    employer_period_end: date | None = None
    clear_employer_period: bool = False
    overridden_monthly_income: Decimal | None = None
    clear_overridden_monthly_income: bool = False
    employer_requests_refund: bool | None = None
    refund_amount_monthly: Decimal | None = None
    naturalytelser_dropped_monthly: Decimal | None = None
    status: str | None = Field(default=None, max_length=20)
    nav_forespoersel_id: str | None = Field(default=None, max_length=64)
    clear_nav_forespoersel_id: bool = False
    contact_name: str | None = Field(default=None, max_length=120)
    contact_phone: str | None = Field(default=None, max_length=32)
    aarsak_innsending: str | None = Field(default=None, max_length=16)
    endring_aarsaker: list[NavEndringAarsakItem] | None = None
    naturalytelser: list[NavNaturalytelseItem] | None = None
    refusjon_endringer: list[NavRefusjonEndringItem] | None = None


class NavLpsStatusResponse(BaseModel):
    company_id: int
    maskinporten_configured: bool
    environment: str
    company_orgnr: str | None
    underenhet_orgnr: str | None
    effective_underenhet_orgnr: str | None
    has_underenhet_configured: bool
    sykepenger_inntektsmelding_ready: bool
    sykepenger_sykmelding_ready: bool
    foreldrepenger_ready: bool
    sif_ready: bool
    approved_resources: list[str]
    missing_resources: list[str]
    open_forespoersler_count: int
    unimported_sykmeldinger_count: int
    last_forespoersler_sync_at: datetime | None
    last_sykmeldinger_sync_at: datetime | None


class NavForespoerselResponse(BaseModel):
    company_id: int
    id: int
    employee_id: int | None
    employee_name: str | None
    fnr_masked: str
    api_family: str
    nav_forespoersel_id: str
    nav_loepenr: int | None
    underenhet_orgnr: str
    ytelse: str
    nav_ytelse_raw: str | None
    forespoersel_type: str | None
    status: str
    first_absence_day: date | None
    inntektsdato: date | None
    periods: list[dict[str, Any]]
    egenmeldinger: list[dict[str, Any]]
    nav_inntektsmelding_id: str | None
    draft_id: int | None
    nav_created_at: datetime | None
    synced_at: datetime
    created_at: datetime


class NavForespoerselListResponse(BaseModel):
    company_id: int
    open_count: int
    items: list[NavForespoerselResponse]


class SyncNavForespoerslerRequest(BaseModel):
    api_families: list[str] | None = None
    fom: date | None = None
    tom: date | None = None


class SyncNavForespoerslerResponse(BaseModel):
    company_id: int
    fetched_count: int
    created_count: int
    updated_count: int
    matched_employees_count: int
    api_families_synced: list[str]
    items: list[NavForespoerselResponse]


class NavSykmeldingResponse(BaseModel):
    company_id: int
    id: int
    employee_id: int | None
    employee_name: str | None
    fnr_masked: str
    absence_record_id: int | None
    nav_sykmelding_id: str
    nav_loepenr: int | None
    underenhet_orgnr: str
    status: str
    start_date: date
    end_date: date
    degree_percent: Decimal
    periods: list[dict[str, Any]]
    egenmeldinger: list[dict[str, Any]]
    followup_note: str | None
    sent_at: datetime | None
    synced_at: datetime
    created_at: datetime


class NavSykmeldingListResponse(BaseModel):
    company_id: int
    unimported_count: int
    items: list[NavSykmeldingResponse]


class SyncNavSykmeldingerRequest(BaseModel):
    fom: date | None = None
    tom: date | None = None


class SyncNavSykmeldingerResponse(BaseModel):
    company_id: int
    fetched_count: int
    created_count: int
    updated_count: int
    matched_employees_count: int
    items: list[NavSykmeldingResponse]


class ImportNavSykmeldingRequest(BaseModel):
    employee_id: int | None = None


class ImportNavSykmeldingResponse(BaseModel):
    company_id: int
    sykmelding: NavSykmeldingResponse
    absence: AbsenceRecordResponse


class CreateDraftFromForespoerselRequest(BaseModel):
    employee_id: int | None = None
    absence_record_id: int | None = None
    overridden_monthly_income: Decimal | None = None
    employer_requests_refund: bool = True
    refund_amount_monthly: Decimal | None = None
    contact_name: str | None = Field(default=None, max_length=120)
    contact_phone: str | None = Field(default=None, max_length=32)
    aarsak_innsending: str = Field(default="Ny", max_length=16)


class NavAinntektComparisonResponse(BaseModel):
    company_id: int
    draft_id: int
    api_family: str
    nav_forespoersel_id: str
    inntektsdato: date
    inntekt_per_maaned: dict[str, Decimal | None]
    gjennomsnitt_av_maaneder: Decimal
    myntos_calculated_monthly_income: Decimal
    effective_monthly_income: Decimal
    difference: Decimal


class SubmitNavInntektsmeldingRequest(BaseModel):
    contact_name: str | None = Field(default=None, max_length=120)
    contact_phone: str | None = Field(default=None, max_length=32)
    aarsak_innsending: str | None = Field(default=None, max_length=16)
    endring_aarsaker: list[NavEndringAarsakItem] | None = None
    naturalytelser: list[NavNaturalytelseItem] | None = None
    refusjon_endringer: list[NavRefusjonEndringItem] | None = None
    omsorgspenger_info: NavOmsorgspengerInfoInput | None = None


# --- Response mappers -----------------------------------------------------------------


def _balance_response(
    company_id: int, view: service.VacationBalanceView
) -> VacationBalanceResponse:
    return VacationBalanceResponse(
        company_id=company_id,
        employee_id=view.employee_id,
        employee_name=view.employee_name,
        employee_number=view.employee_number,
        fnr_masked=view.fnr_masked,
        birth_date=view.birth_date,
        is_age_60_plus=view.is_age_60_plus,
        year=view.year,
        statutory_days=view.statutory_days,
        extra_days=view.extra_days,
        entitled_days=view.entitled_days,
        transferred_days=view.transferred_days,
        total_available_days=view.total_available_days,
        used_days=view.used_days,
        planned_days=view.planned_days,
        remaining_days=view.remaining_days,
        has_custom_entitlement=view.has_custom_entitlement,
    )


def _absence_response(row: AbsenceRecord) -> AbsenceRecordResponse:
    return AbsenceRecordResponse(
        company_id=row.company_id,
        id=row.id,
        employee_id=row.employee_id,
        employee_name=row.employee.full_name if row.employee else "",
        fnr_masked=row.employee.fnr_masked if row.employee else "****** *****",
        kind=row.kind,
        status=row.status,
        start_date=row.start_date,
        end_date=row.end_date,
        calendar_days=(row.end_date - row.start_date).days + 1,
        workdays=row.workdays,
        degree_percent=row.degree_percent,
        employer_period_days=row.employer_period_days,
        nav_period_days=row.nav_period_days,
        notes=row.notes,
        requested_by_user_id=row.requested_by_user_id,
        approved_by_user_id=row.approved_by_user_id,
        approved_at=row.approved_at,
        rejection_reason=row.rejection_reason,
        nav_refund_claim_id=row.nav_refund_claim_id,
        created_at=row.created_at,
    )


def _draft_response(row: InntektsmeldingDraft) -> InntektsmeldingDraftResponse:
    effective = (
        row.overridden_monthly_income
        if row.overridden_monthly_income is not None
        else row.calculated_monthly_income
    )
    cap_monthly = quantize_money(six_g_cap_on(row.first_absence_day) / Decimal("12"))
    return InntektsmeldingDraftResponse(
        company_id=row.company_id,
        id=row.id,
        employee_id=row.employee_id,
        employee_name=row.employee.full_name if row.employee else "",
        fnr_masked=row.employee.fnr_masked if row.employee else "****** *****",
        absence_record_id=row.absence_record_id,
        ytelse=row.ytelse,
        first_absence_day=row.first_absence_day,
        employer_period_start=row.employer_period_start,
        employer_period_end=row.employer_period_end,
        calculated_monthly_income=row.calculated_monthly_income,
        overridden_monthly_income=row.overridden_monthly_income,
        effective_monthly_income=effective,
        monthly_6g_cap=cap_monthly,
        income_basis_note=row.income_basis_note,
        employer_requests_refund=row.employer_requests_refund,
        refund_amount_monthly=row.refund_amount_monthly,
        naturalytelser_dropped_monthly=row.naturalytelser_dropped_monthly,
        status=row.status,
        nav_forespoersel_id=row.nav_forespoersel_id,
        nav_innsending_id=row.nav_innsending_id,
        nav_ytelse_api=row.nav_ytelse_api,
        nav_status=row.nav_status,
        nav_error_code=row.nav_error_code,
        nav_error_message=row.nav_error_message,
        contact_name=row.contact_name,
        contact_phone=row.contact_phone,
        aarsak_innsending=row.aarsak_innsending,
        endring_aarsaker=service.decode_json_list(row.endring_aarsaker_json),
        naturalytelser=service.decode_json_list(row.naturalytelser_json),
        refusjon_endringer=service.decode_json_list(row.refusjon_endringer_json),
        submitted_to_nav_at=row.submitted_to_nav_at,
        submitted_by_user_id=row.submitted_by_user_id,
        nav_status_checked_at=row.nav_status_checked_at,
        nav_ainntekt_avg=row.nav_ainntekt_avg,
        created_at=row.created_at,
    )


def _forespoersel_response(row: NavForespoersel) -> NavForespoerselResponse:
    return NavForespoerselResponse(
        company_id=row.company_id,
        id=row.id,
        employee_id=row.employee_id,
        employee_name=row.employee.full_name if row.employee else None,
        fnr_masked=row.employee.fnr_masked if row.employee else row.fnr_masked,
        api_family=row.api_family,
        nav_forespoersel_id=row.nav_forespoersel_id,
        nav_loepenr=row.nav_loepenr,
        underenhet_orgnr=row.underenhet_orgnr,
        ytelse=row.ytelse,
        nav_ytelse_raw=row.nav_ytelse_raw,
        forespoersel_type=row.forespoersel_type,
        status=row.status,
        first_absence_day=row.first_absence_day,
        inntektsdato=row.inntektsdato,
        periods=service.decode_json_list(row.periods_json),
        egenmeldinger=service.decode_json_list(row.egenmeldinger_json),
        nav_inntektsmelding_id=row.nav_inntektsmelding_id,
        draft_id=row.draft_id,
        nav_created_at=row.nav_created_at,
        synced_at=row.synced_at,
        created_at=row.created_at,
    )


def _sykmelding_response(row: NavSykmelding) -> NavSykmeldingResponse:
    emp_name = row.employee.full_name if row.employee else row.employee_name
    fnr_masked = row.employee.fnr_masked if row.employee else row.fnr_masked
    return NavSykmeldingResponse(
        company_id=row.company_id,
        id=row.id,
        employee_id=row.employee_id,
        employee_name=emp_name,
        fnr_masked=fnr_masked,
        absence_record_id=row.absence_record_id,
        nav_sykmelding_id=row.nav_sykmelding_id,
        nav_loepenr=row.nav_loepenr,
        underenhet_orgnr=row.underenhet_orgnr,
        status=row.status,
        start_date=row.start_date,
        end_date=row.end_date,
        degree_percent=row.degree_percent,
        periods=service.decode_json_list(row.periods_json),
        egenmeldinger=service.decode_json_list(row.egenmeldinger_json),
        followup_note=row.followup_note,
        sent_at=row.sent_at,
        synced_at=row.synced_at,
        created_at=row.created_at,
    )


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
    target_year = year if year is not None else date.today().year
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
) -> AbsenceListResponse:
    """List vacation requests, sick leaves, parental leave, and other absences for the company.

    Supports filtering by ``employee_id``, ``kind`` (``ferie``, ``egenmelding``,
    ``sykemelding``, ``omsorgsdager``, ``foreldrepermisjon``, ``ulonnet_permisjon``,
    ``avspasering``), ``status`` (``utkast``, ``sokt``, ``godkjent``, ``avslatt``,
    ``kansellert``), ``year``, and date window (``from_date`` / ``to_date``).
    Also reports company-wide ``pending_count`` (requests awaiting approval) and
    ``active_sick_count`` as of today. Needs ``ledger:read``; keys need ``read``.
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
    )
    today = date.today()
    pending_count = sum(1 for r in rows if r.status == "sokt")
    active_sick_count = sum(
        1
        for r in rows
        if r.kind in ("egenmelding", "sykemelding")
        and r.status in ("sokt", "godkjent")
        and r.start_date <= today <= r.end_date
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
    409 ``absence_state``. Needs ``ledger:write``; keys need ``post``.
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
    ref_date = as_of if as_of is not None else date.today()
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


# --- Routes: NAV Inntektsmelding drafts & XML/PDF export ------------------------------


@router.get(
    "/companies/{company_id}/fravaer/inntektsmelding",
    summary="List NAV Inntektsmelding drafts",
    openapi_extra=KEY_READ,
)
async def list_inntektsmelding_drafts(
    context: CurrentCompany,
    db: DbSession,
    employee_id: Annotated[int | None, Query()] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
) -> InntektsmeldingListResponse:
    """List NAV Inntektsmelding drafts for the company, optionally filtered by employee or status.

    Employee national IDs are strictly masked (``fnr_masked``) in JSON responses.
    Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_inntektsmelding_drafts(
        db,
        context.company,
        employee_id=employee_id,
        status=status_filter,
    )
    return InntektsmeldingListResponse(
        company_id=context.company.id,
        items=[_draft_response(r) for r in rows],
    )


@router.post(
    "/companies/{company_id}/fravaer/inntektsmelding",
    status_code=status.HTTP_201_CREATED,
    summary="Generate a NAV Inntektsmelding draft",
    openapi_extra=key_write("opprette et utkast til NAV-inntektsmelding"),
)
async def create_inntektsmelding_draft(
    payload: CreateInntektsmeldingRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> InntektsmeldingDraftResponse:
    """Generate a NAV Inntektsmelding draft from the employee's last 3 posted payroll months.

    Computes ``calculated_monthly_income`` per folketrygdloven § 8-28 by averaging
    the 3 calendar months prior to ``first_absence_day`` from posted
    ``PayrollRunLine`` rows (adding back June ``vacation_deduction`` so holiday
    pay settlement does not skew the basis). Falls back cleanly to
    ``Employment.monthly_salary`` with an explicit ``income_basis_note`` when
    fewer than 3 posted runs exist. For ``sykepenger``, defaults
    ``employer_period_start``/``end`` to the 16-day arbeidsgiverperiode starting
    on ``first_absence_day``. Refusals: 404 ``employee_not_found`` or
    ``absence_not_found``, 422 ``invalid_absence_data``. Needs ``ledger:write``;
    keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.create_inntektsmelding_draft(
        db,
        company=context.company,
        employee_id=payload.employee_id,
        ytelse=payload.ytelse,
        first_absence_day=payload.first_absence_day,
        absence_record_id=payload.absence_record_id,
        employer_period_start=payload.employer_period_start,
        employer_period_end=payload.employer_period_end,
        overridden_monthly_income=payload.overridden_monthly_income,
        employer_requests_refund=payload.employer_requests_refund,
        refund_amount_monthly=payload.refund_amount_monthly,
        naturalytelser_dropped_monthly=payload.naturalytelser_dropped_monthly,
        nav_forespoersel_id=payload.nav_forespoersel_id,
        contact_name=payload.contact_name,
        contact_phone=payload.contact_phone,
        aarsak_innsending=payload.aarsak_innsending,
        endring_aarsaker=(
            [item.to_dict() for item in payload.endring_aarsaker]
            if payload.endring_aarsaker is not None
            else None
        ),
        naturalytelser=(
            [item.to_dict() for item in payload.naturalytelser]
            if payload.naturalytelser is not None
            else None
        ),
        refusjon_endringer=(
            [item.to_dict() for item in payload.refusjon_endringer]
            if payload.refusjon_endringer is not None
            else None
        ),
        user_id=user.id,
    )
    return _draft_response(row)


@router.get(
    "/companies/{company_id}/fravaer/inntektsmelding/{draft_id}",
    summary="Get one NAV Inntektsmelding draft",
    openapi_extra=KEY_READ,
)
async def get_inntektsmelding_draft(
    draft_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> InntektsmeldingDraftResponse:
    """Return one NAV Inntektsmelding draft scoped strictly to ``company_id``.

    Returns 404 ``inntektsmelding_not_found`` when ``draft_id`` does not exist
    or belongs to another company. Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    row = await service.get_inntektsmelding_draft(db, context.company, draft_id)
    return _draft_response(row)


@router.patch(
    "/companies/{company_id}/fravaer/inntektsmelding/{draft_id}",
    summary="Update a NAV Inntektsmelding draft",
    openapi_extra=key_write("oppdatere et utkast til NAV-inntektsmelding"),
)
async def update_inntektsmelding_draft(
    draft_id: int,
    payload: UpdateInntektsmeldingRequest,
    context: CurrentCompany,
    db: DbSession,
) -> InntektsmeldingDraftResponse:
    """Update income override, employer period, refund settings, or status on an Inntektsmelding.

    Supports transitioning ``status`` between ``utkast``, ``klar``, and
    ``sendt_manuelt`` once uploaded to Altinn / nav.no. Refusals: 404
    ``inntektsmelding_not_found``, 422 ``invalid_absence_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.update_inntektsmelding_draft(
        db,
        company=context.company,
        draft_id=draft_id,
        employer_period_start=payload.employer_period_start,
        employer_period_end=payload.employer_period_end,
        clear_employer_period=payload.clear_employer_period,
        overridden_monthly_income=payload.overridden_monthly_income,
        clear_overridden_monthly_income=payload.clear_overridden_monthly_income,
        employer_requests_refund=payload.employer_requests_refund,
        refund_amount_monthly=payload.refund_amount_monthly,
        naturalytelser_dropped_monthly=payload.naturalytelser_dropped_monthly,
        status=payload.status,
        nav_forespoersel_id=payload.nav_forespoersel_id,
        clear_nav_forespoersel_id=payload.clear_nav_forespoersel_id,
        contact_name=payload.contact_name,
        contact_phone=payload.contact_phone,
        aarsak_innsending=payload.aarsak_innsending,
        endring_aarsaker=(
            [item.to_dict() for item in payload.endring_aarsaker]
            if payload.endring_aarsaker is not None
            else None
        ),
        naturalytelser=(
            [item.to_dict() for item in payload.naturalytelser]
            if payload.naturalytelser is not None
            else None
        ),
        refusjon_endringer=(
            [item.to_dict() for item in payload.refusjon_endringer]
            if payload.refusjon_endringer is not None
            else None
        ),
    )
    return _draft_response(row)


@router.get(
    "/companies/{company_id}/fravaer/inntektsmelding/{draft_id}/xml",
    summary="Download NAV Inntektsmelding XML",
    openapi_extra=KEY_READ,
)
async def download_inntektsmelding_xml(
    draft_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Download the NAV Inntektsmelding v1 XML (``Inntektsmelding_M``) for manual Altinn upload.

    GDPR safeguard: human browser sessions with ``ledger:write`` receive the
    employee's 11-digit ``arbeidstakerFnr`` ready for Altinn upload, whereas
    agent API keys and read-only viewers receive strictly masked ``fnr_masked``
    so raw national IDs never leak into AI chats. Returns 404
    ``inntektsmelding_not_found`` for other companies. Needs ``ledger:read``;
    keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    include_fnr = context.agent_key is None and has_permission(
        context.membership.role, Permission.LEDGER_WRITE
    )
    xml_str, filename = await service.export_inntektsmelding_xml(
        db,
        company=context.company,
        draft_id=draft_id,
        include_fnr=include_fnr,
    )
    return file_response(
        xml_str.encode("utf-8"),
        media_type="application/xml; charset=utf-8",
        filename=filename,
        fallback="inntektsmelding.xml",
        extra_headers={"Cache-Control": "private, no-store"},
    )


@router.get(
    "/companies/{company_id}/fravaer/inntektsmelding/{draft_id}/pdf",
    summary="Download NAV Inntektsmelding summary PDF",
    openapi_extra=KEY_READ,
)
async def download_inntektsmelding_pdf(
    draft_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Download a printable A4 summary PDF of the NAV Inntektsmelding draft.

    Pure-Python deterministic PDF containing zero employee fødselsnummer (GDPR)
    and no PDF password. Returns 404 ``inntektsmelding_not_found`` for other
    companies. Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    pdf_bytes, filename = await service.export_inntektsmelding_pdf(
        db,
        company=context.company,
        draft_id=draft_id,
    )
    return file_response(
        pdf_bytes,
        media_type=PDF_CONTENT_TYPE,
        filename=filename,
        fallback="inntektsmelding.pdf",
        extra_headers={"Cache-Control": "private, no-store"},
    )


# --- Routes: Live NAV LPS (status, forespørsler, sykmeldinger, A-inntekt, submit) ----


@router.get(
    "/companies/{company_id}/fravaer/nav/status",
    summary="Check NAV LPS integration readiness and queue counts",
    openapi_extra=KEY_READ,
)
async def get_nav_lps_status(
    context: CurrentCompany,
    db: DbSession,
) -> NavLpsStatusResponse:
    """Inspect whether this company is ready for live NAV LPS Inntektsmelding & Sykmelding APIs.

    Reports Maskinporten configuration, target environment (``production`` or
    ``test``), hovedenhet vs. ``PayrollSettings.underenhet_orgnr``, which of the
    four Altinn 3 systembruker NAV resources are approved vs. missing
    (``nav_sykepenger_inntektsmelding``, ``nav_sykepenger_sykmelding``,
    ``nav_foreldrepenger_inntektsmelding``,
    ``nav_sykdom-i-familien_inntektsmelding``), and local counts of open
    forespørsler and unimported sykmeldinger. Needs ``ledger:read``; keys need
    ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    view = await nav_sync.get_nav_lps_status(db, context.company)
    return NavLpsStatusResponse(
        company_id=context.company.id,
        maskinporten_configured=view.maskinporten_configured,
        environment=view.environment,
        company_orgnr=view.company_orgnr,
        underenhet_orgnr=view.underenhet_orgnr,
        effective_underenhet_orgnr=view.effective_underenhet_orgnr,
        has_underenhet_configured=view.has_underenhet_configured,
        sykepenger_inntektsmelding_ready=view.sykepenger_inntektsmelding_ready,
        sykepenger_sykmelding_ready=view.sykepenger_sykmelding_ready,
        foreldrepenger_ready=view.foreldrepenger_ready,
        sif_ready=view.sif_ready,
        approved_resources=list(view.approved_resources),
        missing_resources=list(view.missing_resources),
        open_forespoersler_count=view.open_forespoersler_count,
        unimported_sykmeldinger_count=view.unimported_sykmeldinger_count,
        last_forespoersler_sync_at=view.last_forespoersler_sync_at,
        last_sykmeldinger_sync_at=view.last_sykmeldinger_sync_at,
    )


@router.get(
    "/companies/{company_id}/fravaer/nav/forespoersler",
    summary="List synced NAV Inntektsmelding requests (forespørsler)",
    openapi_extra=KEY_READ,
)
async def list_nav_forespoersler(
    context: CurrentCompany,
    db: DbSession,
    api_family: Annotated[str | None, Query()] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    employee_id: Annotated[int | None, Query()] = None,
) -> NavForespoerselListResponse:
    """List synced NAV requests (forespørsler om inntektsmelding) stored for this company.

    Supports filtering by ``api_family`` (``sykepenger``, ``foreldrepenger``,
    ``sif``), NAV ``status``, and matched ``employee_id``. Employee national
    IDs are never stored in plaintext and are strictly masked (``fnr_masked``).
    Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await nav_sync.list_nav_forespoersler(
        db,
        context.company,
        api_family=api_family,
        status=status_filter,
        employee_id=employee_id,
    )
    open_count = sum(1 for r in rows if r.status.upper() in nav_sync._OPEN_FORESPOERSEL_STATUSES)
    return NavForespoerselListResponse(
        company_id=context.company.id,
        open_count=open_count,
        items=[_forespoersel_response(r) for r in rows],
    )


@router.post(
    "/companies/{company_id}/fravaer/nav/forespoersler/hent",
    summary="Sync Inntektsmelding requests (forespørsler) from NAV",
    openapi_extra=key_send("hente forespørsler om inntektsmelding fra NAV"),
)
async def sync_nav_forespoersler(
    context: CurrentCompany,
    db: DbSession,
    payload: SyncNavForespoerslerRequest | None = None,
) -> SyncNavForespoerslerResponse:
    """Fetch new or updated Inntektsmelding requests from NAV's LPS APIs.

    Authenticates with a raw Maskinporten systembruker JWT for the company's
    hovedenhet and queries NAV using ``PayrollSettings.underenhet_orgnr``
    (falling back to ``company.orgnr``). When ``api_families`` is omitted,
    syncs every family (``sykepenger``, ``foreldrepenger``, ``sif``) whose
    Altinn 3 systembruker resource is approved. Incoming employee national IDs
    are matched against ``Employee.fnr_hmac`` and never persisted in plaintext.
    Leaves Myntos: agent keys always wait for human approval (202
    ``approval_pending``). Refusals: 422 ``invalid_absence_data``, 502
    ``nav_inntektsmelding_remote``, 503 ``nav_inntektsmelding_not_available``.
    Needs ``ledger:write``; keys need ``post`` (always held).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or SyncNavForespoerslerRequest()
    result = await nav_sync.sync_nav_forespoersler(
        db,
        context.company,
        api_families=body.api_families,
        fom=body.fom,
        tom=body.tom,
    )
    return SyncNavForespoerslerResponse(
        company_id=context.company.id,
        fetched_count=result.fetched_count,
        created_count=result.created_count,
        updated_count=result.updated_count,
        matched_employees_count=result.matched_employees_count,
        api_families_synced=list(result.api_families_synced),
        items=[_forespoersel_response(r) for r in result.items],
    )


@router.get(
    "/companies/{company_id}/fravaer/nav/sykmeldinger",
    summary="List synced NAV digital sick notes (sykmeldinger)",
    openapi_extra=KEY_READ,
)
async def list_nav_sykmeldinger(
    context: CurrentCompany,
    db: DbSession,
    employee_id: Annotated[int | None, Query()] = None,
    only_unimported: Annotated[bool, Query()] = False,
) -> NavSykmeldingListResponse:
    """List digital sick notes (sykmeldinger) synced from NAV for this company.

    Supports filtering by matched ``employee_id`` and ``only_unimported=true``
    to show only sick notes not yet imported into the absence register
    (``absence_record_id IS NULL``). National IDs are strictly masked. Needs
    ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await nav_sync.list_nav_sykmeldinger(
        db,
        context.company,
        employee_id=employee_id,
        only_unimported=only_unimported,
    )
    unimported_count = sum(1 for r in rows if r.absence_record_id is None)
    return NavSykmeldingListResponse(
        company_id=context.company.id,
        unimported_count=unimported_count,
        items=[_sykmelding_response(r) for r in rows],
    )


@router.post(
    "/companies/{company_id}/fravaer/nav/sykmeldinger/hent",
    summary="Sync digital sick notes (sykmeldinger) from NAV",
    openapi_extra=key_send("hente sykmeldinger fra NAV"),
)
async def sync_nav_sykmeldinger(
    context: CurrentCompany,
    db: DbSession,
    payload: SyncNavSykmeldingerRequest | None = None,
) -> SyncNavSykmeldingerResponse:
    """Fetch digital sick notes (sykmeldinger) from NAV Sykepenger LPS API.

    Requires an approved Altinn 3 systembruker covering
    ``nav_sykepenger_sykmelding`` (scope ``nav:helseytelser/sykepenger``).
    Uses incremental ``fraLoepenr`` polling when ``fom`` and ``tom`` are
    omitted, matches employees by keyed ``fnr_hmac``, and encrypts sensitive
    sick-note details at rest. Leaves Myntos: agent keys always wait for human
    approval (202 ``approval_pending``). Refusals: 422 ``invalid_absence_data``,
    502 ``nav_inntektsmelding_remote``, 503
    ``nav_inntektsmelding_not_available``. Needs ``ledger:write``; keys need
    ``post`` (always held).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or SyncNavSykmeldingerRequest()
    result = await nav_sync.sync_nav_sykmeldinger(
        db,
        context.company,
        fom=body.fom,
        tom=body.tom,
    )
    return SyncNavSykmeldingerResponse(
        company_id=context.company.id,
        fetched_count=result.fetched_count,
        created_count=result.created_count,
        updated_count=result.updated_count,
        matched_employees_count=result.matched_employees_count,
        items=[_sykmelding_response(r) for r in result.items],
    )


@router.post(
    "/companies/{company_id}/fravaer/nav/sykmeldinger/{sykmelding_id}/importer",
    status_code=status.HTTP_201_CREATED,
    summary="Import a synced NAV sykmelding into the absence list",
    openapi_extra=key_write("importere en NAV-sykmelding til fraværslisten"),
)
async def import_nav_sykmelding(
    sykmelding_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: ImportNavSykmeldingRequest | None = None,
) -> ImportNavSykmeldingResponse:
    """Create a ``sykemelding`` absence record from a synced NAV sykmelding.

    Computes Norwegian workdays (excluding public holidays) and updates the
    employee's 16-day arbeidsgiverperiode (folketrygdloven § 8-19) and
    statutory follow-up calendar. Optionally accepts ``employee_id`` when the
    sykmelding could not be matched automatically during sync. Refusals: 404
    ``nav_sykmelding_not_found`` or ``employee_not_found``, 409
    ``nav_inntektsmelding_state`` (already imported or unmatched employee) or
    ``absence_overlap``. Needs ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or ImportNavSykmeldingRequest()
    sykm, absence = await nav_sync.import_nav_sykmelding(
        db,
        context.company,
        sykmelding_id,
        employee_id=body.employee_id,
        user_id=user.id,
    )
    return ImportNavSykmeldingResponse(
        company_id=context.company.id,
        sykmelding=_sykmelding_response(sykm),
        absence=_absence_response(absence),
    )


@router.get(
    "/companies/{company_id}/fravaer/nav/sykmeldinger/{sykmelding_id}/pdf",
    summary="Download NAV official sykmelding PDF (human session only)",
)
async def download_nav_sykmelding_pdf(
    sykmelding_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Fetch and stream NAV's official PDF for a synced sykmelding.

    GDPR restriction: NAV's official sykmelding PDF contains the employee's
    unmasked 11-digit fødselsnummer and sensitive medical leave information, so
    this route is strictly closed to agent API keys and requires a human
    session with ``ledger:write``. Enforces strict UUID validation and a 10 MB
    download cap. Refusals: 404 ``nav_sykmelding_not_found``, 502
    ``nav_inntektsmelding_remote``, 503 ``nav_inntektsmelding_not_available``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    pdf_bytes, filename = await nav_sync.fetch_nav_sykmelding_pdf(
        db,
        context.company,
        sykmelding_id,
    )
    return file_response(
        pdf_bytes,
        media_type=PDF_CONTENT_TYPE,
        filename=filename,
        fallback="sykmelding.pdf",
        extra_headers={"Cache-Control": "private, no-store"},
    )


@router.post(
    "/companies/{company_id}/fravaer/nav/forespoersler/{forespoersel_id}/utkast",
    status_code=status.HTTP_201_CREATED,
    summary="Create an Inntektsmelding draft from a synced NAV forespørsel",
    openapi_extra=key_write("opprette inntektsmeldingsutkast fra en NAV-forespørsel"),
)
async def create_draft_from_nav_forespoersel(
    forespoersel_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: CreateDraftFromForespoerselRequest | None = None,
) -> InntektsmeldingDraftResponse:
    """Pre-fill a new ``InntektsmeldingDraft`` linked to a synced NAV forespørsel.

    Calculates 3-month § 8-28 monthly salary from posted payroll runs (falling
    back to ``Employment.monthly_salary``), copies the NAV forespørsel UUID and
    employer period dates when present, and links the new draft back onto the
    forespørsel row. Pass ``aarsak_innsending="Endring"`` to create a new
    amendment draft for an already-answered forespørsel. Refusals: 404
    ``nav_forespoersel_not_found`` or ``employee_not_found``, 409
    ``nav_inntektsmelding_state``, 422 ``invalid_absence_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or CreateDraftFromForespoerselRequest()
    draft = await nav_sync.create_draft_from_forespoersel(
        db,
        context.company,
        forespoersel_id,
        employee_id=body.employee_id,
        absence_record_id=body.absence_record_id,
        overridden_monthly_income=body.overridden_monthly_income,
        employer_requests_refund=body.employer_requests_refund,
        refund_amount_monthly=body.refund_amount_monthly,
        contact_name=body.contact_name,
        contact_phone=body.contact_phone,
        aarsak_innsending=body.aarsak_innsending,
        user_id=user.id,
    )
    return _draft_response(draft)


@router.post(
    "/companies/{company_id}/fravaer/inntektsmelding/{draft_id}/nav-inntekt",
    summary="Fetch NAV A-inntekt 3-month comparison for an Inntektsmelding draft",
    openapi_extra=key_send("hente A-inntekt-grunnlag fra NAV for inntektsmelding"),
)
async def fetch_nav_ainntekt_for_draft(
    draft_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> NavAinntektComparisonResponse:
    """Query NAV's A-inntekt comparison endpoint for a draft linked to a NAV forespørsel.

    Calls ``GET /v1/inntekt`` (Sykepenger) or ``GET /v1/inntekt/{forespoerselId}``
    (Foreldrepenger / K9), saves NAV's 3-month average onto
    ``draft.nav_ainntekt_avg``, and returns the month-by-month breakdown
    alongside Myntos's calculated income and exact ``Decimal`` difference.
    Leaves Myntos: agent keys always wait for human approval (202
    ``approval_pending``). Refusals: 404 ``inntektsmelding_not_found``, 409
    ``nav_inntektsmelding_state`` (missing ``nav_forespoersel_id``), 502
    ``nav_inntektsmelding_remote``, 503 ``nav_inntektsmelding_not_available``.
    Needs ``ledger:write``; keys need ``post`` (always held).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    comparison = await nav_sync.fetch_nav_ainntekt_for_draft(db, context.company, draft_id)
    return NavAinntektComparisonResponse(
        company_id=context.company.id,
        draft_id=comparison.draft_id,
        api_family=comparison.api_family,
        nav_forespoersel_id=comparison.nav_forespoersel_id,
        inntektsdato=comparison.inntektsdato,
        inntekt_per_maaned=comparison.inntekt_per_maaned,
        gjennomsnitt_av_maaneder=comparison.gjennomsnitt_av_maaneder,
        myntos_calculated_monthly_income=comparison.myntos_calculated_monthly_income,
        effective_monthly_income=comparison.effective_monthly_income,
        difference=comparison.difference,
    )


@router.post(
    "/companies/{company_id}/fravaer/inntektsmelding/{draft_id}/send",
    summary="Submit an Inntektsmelding directly to NAV via Maskinporten LPS API",
    openapi_extra=key_send("sende inntektsmelding direkte til NAV"),
)
async def send_inntektsmelding_to_nav(
    draft_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: SubmitNavInntektsmeldingRequest | None = None,
) -> InntektsmeldingDraftResponse:
    """Submit an Inntektsmelding draft live to NAV (Sykepenger, Foreldrepenger, or K9).

    Dispatches automatically to the right NAV LPS API based on ``ytelse`` /
    ``nav_ytelse_api``, including self-initiated omsorgspenger refund claims
    (``omsorgspenger_info`` without a prior ``nav_forespoersel_id``). Requires
    ``contact_phone`` (either stored on the draft or supplied in the request)
    and an approved Altinn 3 systembruker covering the matching NAV resource.
    Leaves Myntos: agent keys always wait for human approval on
    ``/godkjenning/`` (202 ``approval_pending``). Refusals: 404
    ``inntektsmelding_not_found``, 409 ``nav_inntektsmelding_state`` (already
    sent without ``Endring``, missing ``nav_forespoersel_id``, or NAV 409
    duplicate), 422 ``invalid_absence_data``, 502
    ``nav_inntektsmelding_remote``, 503 ``nav_inntektsmelding_not_available``.
    Needs ``ledger:write``; keys need ``post`` (always held).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or SubmitNavInntektsmeldingRequest()
    draft = await nav_sync.submit_inntektsmelding_to_nav(
        db,
        context.company,
        draft_id,
        contact_name=body.contact_name,
        contact_phone=body.contact_phone,
        aarsak_innsending=body.aarsak_innsending,
        endring_aarsaker=(
            [item.to_dict() for item in body.endring_aarsaker]
            if body.endring_aarsaker is not None
            else None
        ),
        naturalytelser=(
            [item.to_dict() for item in body.naturalytelser]
            if body.naturalytelser is not None
            else None
        ),
        refusjon_endringer=(
            [item.to_dict() for item in body.refusjon_endringer]
            if body.refusjon_endringer is not None
            else None
        ),
        omsorgspenger_info=(
            body.omsorgspenger_info.to_dict() if body.omsorgspenger_info is not None else None
        ),
        user_id=user.id,
    )
    return _draft_response(draft)


@router.post(
    "/companies/{company_id}/fravaer/inntektsmelding/{draft_id}/oppdater-status",
    summary="Poll NAV for the status of a submitted Inntektsmelding",
    openapi_extra=key_send("hente status for innsendt inntektsmelding fra NAV"),
)
async def refresh_inntektsmelding_nav_status(
    draft_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> InntektsmeldingDraftResponse:
    """Poll NAV for the latest validation status of an already-submitted Inntektsmelding.

    Updates ``nav_status``, ``status`` (``sendt_nav`` / ``godkjent_nav`` /
    ``avvist_nav``), ``nav_error_code``, ``nav_error_message``, and
    ``nav_status_checked_at`` on the draft. Leaves Myntos: agent keys always
    wait for human approval (202 ``approval_pending``). Refusals: 404
    ``inntektsmelding_not_found``, 409 ``nav_inntektsmelding_state`` (not yet
    submitted to NAV), 502 ``nav_inntektsmelding_remote``, 503
    ``nav_inntektsmelding_not_available``. Needs ``ledger:write``; keys need
    ``post`` (always held).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    draft = await nav_sync.refresh_nav_inntektsmelding_status(db, context.company, draft_id)
    return _draft_response(draft)
