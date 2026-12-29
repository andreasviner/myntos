"""Pydantic request and response schemas for vacation, absences, and NAV Inntektsmelding."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field, model_validator

from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn._decimals import MAX_PAYROLL_AMOUNT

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

    @model_validator(mode="after")
    def _validate_dates(self) -> NavEndringAarsakItem:
        if self.fom is not None and self.tom is not None and self.tom < self.fom:
            raise ValueError("til-dato kan ikke være før fra-dato")
        return self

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
    beloep_per_maaned: Decimal = Field(ge=ZERO, le=MAX_PAYROLL_AMOUNT, allow_inf_nan=False)
    bortfaller_fra: date
    bortfaller_til: date | None = None

    @model_validator(mode="after")
    def _validate_dates(self) -> NavNaturalytelseItem:
        if self.bortfaller_til is not None and self.bortfaller_til < self.bortfaller_fra:
            raise ValueError("til-dato kan ikke være før fra-dato")
        return self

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
    beloep_per_maaned: Decimal = Field(ge=ZERO, le=MAX_PAYROLL_AMOUNT, allow_inf_nan=False)
    startdato: date

    def to_dict(self) -> dict[str, Any]:
        return {
            "beloep_per_maaned": f"{quantize_money(self.beloep_per_maaned):.2f}",
            "startdato": self.startdato.isoformat(),
        }


class NavDatePeriodItem(BaseModel):
    fom: date
    tom: date

    @model_validator(mode="after")
    def _validate_dates(self) -> NavDatePeriodItem:
        if self.tom < self.fom:
            raise ValueError("til-dato kan ikke være før fra-dato")
        return self

    def to_dict(self) -> dict[str, str]:
        return {"fom": self.fom.isoformat(), "tom": self.tom.isoformat()}


class NavPartialDayItem(BaseModel):
    dato: date
    timer: Decimal = Field(gt=ZERO, le=Decimal("24.00"), allow_inf_nan=False)

    def to_dict(self) -> dict[str, Any]:
        return {"dato": self.dato.isoformat(), "timer": f"{quantize_money(self.timer):.2f}"}


class NavOmsorgspengerInfoInput(BaseModel):
    har_utbetalt_pliktige_dager: bool = True
    fravaer_hele_dagen_perioder: list[NavDatePeriodItem] = Field(
        default_factory=list, max_length=200
    )
    fravaer_deler_av_dager: list[NavPartialDayItem] = Field(default_factory=list, max_length=200)
    trukket_perioder: list[NavDatePeriodItem] = Field(default_factory=list, max_length=200)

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
    endring_aarsaker: list[NavEndringAarsakItem] | None = Field(default=None, max_length=50)
    naturalytelser: list[NavNaturalytelseItem] | None = Field(default=None, max_length=50)
    refusjon_endringer: list[NavRefusjonEndringItem] | None = Field(default=None, max_length=50)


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
    endring_aarsaker: list[NavEndringAarsakItem] | None = Field(default=None, max_length=50)
    naturalytelser: list[NavNaturalytelseItem] | None = Field(default=None, max_length=50)
    refusjon_endringer: list[NavRefusjonEndringItem] | None = Field(default=None, max_length=50)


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
    api_families: list[str] | None = Field(default=None, max_length=16)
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
    endring_aarsaker: list[NavEndringAarsakItem] | None = Field(default=None, max_length=50)
    naturalytelser: list[NavNaturalytelseItem] | None = Field(default=None, max_length=50)
    refusjon_endringer: list[NavRefusjonEndringItem] | None = Field(default=None, max_length=50)
    omsorgspenger_info: NavOmsorgspengerInfoInput | None = None
