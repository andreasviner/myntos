"""Core Pydantic request/response schemas for payroll settings, employees, and runs."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from myntos.domain.lonn import feriepenger

_BOUNDED_INPUT_STR = Annotated[str, Field(max_length=64)]
_OTP_RATE_ERROR = "OTP-sats må være mellom 0 % og 25 % (0.00 til 0.25)"


class PayrollSettingsResponse(BaseModel):
    company_id: int
    underenhet_orgnr: str | None
    aga_zone: str
    aga_beregningsregel: str
    aga_rate: Decimal
    default_feriepenger_rate: Decimal
    otp_rate: Decimal
    otp_provider_name: str | None
    otp_provider_orgnr: str | None
    default_payday_day: int
    show_manual_tax_withholding: bool
    skatteetaten_payment_account: str
    pii_configured: bool
    skattekort_available: bool
    systembruker_skattekort_klar: bool
    feriepenger_catchup_warnings: list[str] = Field(default_factory=list)
    updated_at: datetime


class UpdatePayrollSettingsRequest(BaseModel):
    underenhet_orgnr: str | None = Field(default=None, max_length=32)
    aga_zone: str = Field(default="1", max_length=16)
    aga_beregningsregel: str = Field(default="generelleNaeringer", max_length=32)
    default_feriepenger_rate: Decimal | _BOUNDED_INPUT_STR = Field(
        default=feriepenger.RATE_FIVE_WEEKS
    )
    otp_rate: Decimal | _BOUNDED_INPUT_STR = Field(default=Decimal("0.0200"))
    otp_provider_name: str | None = Field(default=None, max_length=128)
    otp_provider_orgnr: str | None = Field(default=None, max_length=32)
    default_payday_day: int | _BOUNDED_INPUT_STR = Field(default=25)
    show_manual_tax_withholding: bool | None = None


class EmploymentResponse(BaseModel):
    id: int
    employee_id: int
    arbeidsforhold_id: str
    employment_type: str
    start_date: date
    end_date: date | None
    end_reason: str | None
    occupation_code: str | None
    fte_percent: Decimal
    hours_per_week: Decimal
    salary_type: str
    monthly_salary: Decimal
    remuneration_type: str
    working_time_scheme: str
    is_primary: bool


class EmployeeTaxCardResponse(BaseModel):
    year: int
    skattekort_type: str
    skattekort_tabell: str | None
    skattekort_prosent: Decimal | None
    skattekort_frikort_belop: Decimal | None
    skattekort_frikort_brukt: Decimal
    skattekort_source: str | None
    skattekort_fetched_at: datetime | None


class EmployeeResponse(BaseModel):
    id: int
    user_id: int | None
    employee_number: str | None
    full_name: str
    email: str | None
    bank_account: str | None
    fnr_masked: str
    birth_date: date | None
    address_line: str | None
    postal_code: str | None
    city: str | None
    country_code: str
    feriepenger_rate: Decimal | None
    skattekort_type: str
    skattekort_year: int | None
    skattekort_tabell: str | None
    skattekort_prosent: Decimal | None
    skattekort_frikort_belop: Decimal | None
    skattekort_frikort_brukt: Decimal
    skattekort_source: str | None
    skattekort_fetched_at: datetime | None
    extra_tax_amount: Decimal | None
    extra_tax_min_percent: Decimal | None
    is_active: bool
    employments: list[EmploymentResponse]
    tax_cards: list[EmployeeTaxCardResponse] = Field(default_factory=list)


class CreateEmployeeRequest(BaseModel):
    full_name: str = Field(max_length=255)
    fnr: str = Field(max_length=32)
    employee_number: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=255)
    bank_account: str | None = Field(default=None, max_length=32)
    birth_date: date | _BOUNDED_INPUT_STR | None = None
    address_line: str | None = Field(default=None, max_length=255)
    postal_code: str | None = Field(default=None, max_length=16)
    city: str | None = Field(default=None, max_length=128)
    country_code: str = Field(default="NO", max_length=32)
    feriepenger_rate: Decimal | _BOUNDED_INPUT_STR | None = None
    extra_tax_amount: Decimal | _BOUNDED_INPUT_STR | None = None
    extra_tax_min_percent: Decimal | _BOUNDED_INPUT_STR | None = None


class UpdateEmployeeRequest(BaseModel):
    full_name: str | None = Field(default=None, max_length=255)
    employee_number: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=255)
    bank_account: str | None = Field(default=None, max_length=32)
    birth_date: date | _BOUNDED_INPUT_STR | None = None
    address_line: str | None = Field(default=None, max_length=255)
    postal_code: str | None = Field(default=None, max_length=16)
    city: str | None = Field(default=None, max_length=128)
    country_code: str | None = Field(default=None, max_length=32)
    feriepenger_rate: Decimal | _BOUNDED_INPUT_STR | None = None
    clear_feriepenger_rate: bool = False
    extra_tax_amount: Decimal | _BOUNDED_INPUT_STR | None = None
    clear_extra_tax_amount: bool = False
    extra_tax_min_percent: Decimal | _BOUNDED_INPUT_STR | None = None
    clear_extra_tax_min_percent: bool = False
    is_active: bool | None = None


class ManualSkattekortRequest(BaseModel):
    skattekort_type: str = Field(max_length=32)
    year: int | _BOUNDED_INPUT_STR
    tabellnummer: str | None = Field(default=None, max_length=16)
    prosent: Decimal | _BOUNDED_INPUT_STR | None = None
    frikort_belop: Decimal | _BOUNDED_INPUT_STR | None = None
    frikort_brukt: Decimal | _BOUNDED_INPUT_STR | None = None


class FetchSkattekortRequest(BaseModel):
    year: int | _BOUNDED_INPUT_STR
    employee_ids: list[int] | None = Field(default=None, max_length=500)


class FetchSkattekortResponse(BaseModel):
    year: int
    updated_count: int
    employees: list[EmployeeResponse]


class CreateEmploymentRequest(BaseModel):
    # User-typed numeric/date strings from the novalidate employment form are
    # parsed into Decimal/date in the route handler so blank inputs, Norwegian
    # thousand spaces or commas ("55 000,00"), and typos return localized 422
    # domain refusals (WARNING) instead of English Pydantic 422s logged at
    # ERROR on /drift/. Missing required keys and non-scalar JSON types still
    # raise RequestValidationError.
    start_date: date | _BOUNDED_INPUT_STR
    monthly_salary: Decimal | _BOUNDED_INPUT_STR
    arbeidsforhold_id: str | None = Field(default=None, max_length=64)
    employment_type: str = Field(default="ordinaertArbeidsforhold", max_length=64)
    end_date: date | _BOUNDED_INPUT_STR | None = None
    end_reason: str | None = Field(default=None, max_length=64)
    occupation_code: str | None = Field(default=None, max_length=16)
    fte_percent: Decimal | _BOUNDED_INPUT_STR = Field(default=Decimal("100.00"))
    hours_per_week: Decimal | _BOUNDED_INPUT_STR = Field(default=Decimal("37.50"))
    salary_type: str = Field(default="fastloenn", max_length=32)
    remuneration_type: str | None = Field(default=None, max_length=32)
    working_time_scheme: str = Field(default="ikkeSkift", max_length=32)
    is_primary: bool = True


class UpdateEmploymentRequest(BaseModel):
    start_date: date | _BOUNDED_INPUT_STR | None = None
    monthly_salary: Decimal | _BOUNDED_INPUT_STR | None = None
    fte_percent: Decimal | _BOUNDED_INPUT_STR | None = None
    hours_per_week: Decimal | _BOUNDED_INPUT_STR | None = None
    occupation_code: str | None = Field(default=None, max_length=16)
    salary_type: str | None = Field(default=None, max_length=32)
    remuneration_type: str | None = Field(default=None, max_length=32)
    end_date: date | _BOUNDED_INPUT_STR | None = None
    clear_end_date: bool = False
    end_reason: str | None = Field(default=None, max_length=64)
    is_primary: bool | None = None


class PayrollLineOverrideRequest(BaseModel):
    employee_id: int
    base_salary: Decimal | _BOUNDED_INPUT_STR | None = None
    bonus: Decimal | _BOUNDED_INPUT_STR = Decimal("0.00")
    other_taxable: Decimal | _BOUNDED_INPUT_STR = Decimal("0.00")
    vacation_deduction: Decimal | _BOUNDED_INPUT_STR = Decimal("0.00")
    holiday_pay_payout: Decimal | _BOUNDED_INPUT_STR | None = None
    holiday_pay_earning_year: Literal["prior", "current"] | int | _BOUNDED_INPUT_STR | None = None
    holiday_pay_prior_year_part: Decimal | _BOUNDED_INPUT_STR | None = None
    holiday_pay_same_year_part: Decimal | _BOUNDED_INPUT_STR | None = None
    extra_tax_amount: Decimal | _BOUNDED_INPUT_STR | None = None
    extra_tax_min_percent: Decimal | _BOUNDED_INPUT_STR | None = None
    target_forskuddstrekk: Decimal | _BOUNDED_INPUT_STR | None = None


class PayrollDraftLineOverrideRequest(BaseModel):
    """Partial per-employee override when editing an unposted draft payroll run."""

    employee_id: int
    base_salary: Decimal | _BOUNDED_INPUT_STR | None = None
    bonus: Decimal | _BOUNDED_INPUT_STR | None = None
    other_taxable: Decimal | _BOUNDED_INPUT_STR | None = None
    vacation_deduction: Decimal | _BOUNDED_INPUT_STR | None = None
    holiday_pay_payout: Decimal | _BOUNDED_INPUT_STR | None = None
    holiday_pay_earning_year: Literal["prior", "current"] | int | _BOUNDED_INPUT_STR | None = None
    holiday_pay_prior_year_part: Decimal | _BOUNDED_INPUT_STR | None = None
    holiday_pay_same_year_part: Decimal | _BOUNDED_INPUT_STR | None = None
    extra_tax_amount: Decimal | _BOUNDED_INPUT_STR | None = None
    extra_tax_min_percent: Decimal | _BOUNDED_INPUT_STR | None = None
    clear_extra_tax_amount_override: bool = False
    clear_extra_tax_min_percent_override: bool = False
    target_forskuddstrekk: Decimal | _BOUNDED_INPUT_STR | None = None
    clear_target_forskuddstrekk_override: bool = False


class PayrollVariableLineRequest(BaseModel):
    employee_id: int
    kind: str = Field(default="", max_length=24)
    description: str = Field(default="", max_length=255)
    hours: Decimal | _BOUNDED_INPUT_STR | None = None
    rate: Decimal | _BOUNDED_INPUT_STR | None = None
    amount: Decimal | _BOUNDED_INPUT_STR | None = None
    feriepenger_eligible: bool | None = None
    is_net_deduction: bool = False
    pay_code_id: int | None = None
    gl_account: str | None = Field(default=None, max_length=32)
    aga_liable: bool | None = None
    taxable: bool | None = None
    amelding_beskrivelse: str | None = Field(default=None, max_length=64)


class UpdatePayrollRunDraftRequest(BaseModel):
    """Partial update payload for an unposted ``utkast`` payroll run."""

    payday: date | _BOUNDED_INPUT_STR | None = None
    is_june_settlement: bool | None = None
    halv_skatt: bool | None = None
    overrides: list[PayrollDraftLineOverrideRequest] | None = Field(default=None, max_length=500)
    variable_lines: list[PayrollVariableLineRequest] | None = Field(default=None, max_length=1000)
    travel_claim_ids: list[int] | None = Field(default=None, max_length=500)


class PayrollVariableLineResponse(BaseModel):
    id: int | None = None
    employee_id: int
    kind: str
    description: str
    hours: Decimal | None
    rate: Decimal | None
    amount: Decimal
    feriepenger_eligible: bool
    is_net_deduction: bool
    pay_code_id: int | None = None
    gl_account: str | None = None
    aga_liable: bool = True
    taxable: bool = True
    amelding_beskrivelse: str | None = None


class PayrollRunBenefitLineResponse(BaseModel):
    id: int | None = None
    benefit_id: int | None = None
    benefit_kind: str
    description: str
    gl_account: str
    taxable_value: Decimal


class PayrollRunDeductionLineResponse(BaseModel):
    id: int | None = None
    deduction_id: int | None = None
    deduction_kind: str
    creditor_name: str
    gl_account: str
    amount: Decimal


class ReadyTravelClaimResponse(BaseModel):
    id: int
    claim_number: int
    claim_type: str
    status: str
    employee_id: int | None
    matched_employee_id: int | None
    matched_employee_name: str | None
    claimant_name: str
    title: str
    total_amount: Decimal
    tax_free_amount: Decimal
    taxable_amount: Decimal
    km_total: Decimal
    taxable_km_excess: Decimal
    taxable_diett_excess: Decimal
    is_booked: bool


class LinkedTravelClaimResponse(BaseModel):
    id: int
    claim_number: int
    claim_type: str
    status: str
    employee_id: int | None
    claimant_name: str
    title: str
    total_amount: Decimal
    tax_free_amount: Decimal
    taxable_amount: Decimal
    is_booked: bool


class PayrollRunInputRequest(BaseModel):
    year: int | _BOUNDED_INPUT_STR
    month: int | _BOUNDED_INPUT_STR
    payday: date | _BOUNDED_INPUT_STR | None = None
    is_june_settlement: bool = False
    halv_skatt: bool = False
    allow_duplicate: bool = False
    draft_run_id: int | None = None
    overrides: list[PayrollLineOverrideRequest] = Field(default_factory=list, max_length=500)
    variable_lines: list[PayrollVariableLineRequest] = Field(default_factory=list, max_length=1000)
    travel_claim_ids: list[int] = Field(default_factory=list, max_length=500)


class PostPayrollRunRequest(BaseModel):
    """Optional confirmation body when posting an intentional second payroll run in one month."""

    allow_duplicate: bool = False


class PlannedVoucherLineResponse(BaseModel):
    account_number: str
    description: str
    debit: Decimal
    credit: Decimal


class PayrollPreviewLineResponse(BaseModel):
    employee_id: int
    employment_id: int | None
    employee_name: str
    fnr_masked: str
    skattekort_type: str
    skattekort_tabell: str | None
    skattekort_prosent: Decimal | None
    base_salary: Decimal
    bonus: Decimal
    other_taxable: Decimal
    vacation_deduction: Decimal
    holiday_pay_payout: Decimal
    holiday_pay_prior_year_part: Decimal | None = None
    holiday_pay_same_year_part: Decimal | None = None
    requires_holiday_pay_year_choice: bool = False
    travel_tax_free: Decimal
    travel_taxable: Decimal
    net_deduction: Decimal
    taxable_benefits: Decimal
    garnishment_deduction: Decimal
    gross_salary: Decimal
    forskuddstrekk: Decimal
    extra_forskuddstrekk: Decimal
    extra_tax_override_amount: Decimal | None = None
    extra_tax_override_min_percent: Decimal | None = None
    target_forskuddstrekk_override: Decimal | None = None
    net_pay: Decimal
    feriepenger_basis: Decimal
    feriepenger_rate: Decimal
    feriepenger_accrued: Decimal
    aga_basis: Decimal
    aga_amount: Decimal
    aga_feriepenger_accrued: Decimal
    otp_basis: Decimal
    otp_amount: Decimal
    variable_lines: list[PayrollVariableLineResponse]
    benefit_lines: list[PayrollRunBenefitLineResponse]
    deduction_lines: list[PayrollRunDeductionLineResponse]


class PayrollPreviewResponse(BaseModel):
    year: int
    month: int
    period: str
    payday: date
    is_june_settlement: bool
    halv_skatt: bool
    aga_zone: str
    aga_beregningsregel: str
    aga_rate: Decimal
    otp_rate: Decimal
    forskuddstrekk_due_date: date
    aga_due_date: date
    skatteetaten_payment_account: str
    total_gross: Decimal
    total_holiday_pay_payout: Decimal
    total_vacation_deduction: Decimal
    total_forskuddstrekk: Decimal
    total_net: Decimal
    total_aga: Decimal
    total_feriepenger_accrued: Decimal
    total_aga_feriepenger_accrued: Decimal
    total_otp: Decimal
    total_travel_tax_free: Decimal
    total_travel_taxable: Decimal
    total_net_deduction: Decimal
    total_taxable_benefits: Decimal
    total_garnishment_deduction: Decimal
    lines: list[PayrollPreviewLineResponse]
    voucher_lines: list[PlannedVoucherLineResponse]
    travel_claims: list[LinkedTravelClaimResponse]
    warnings: list[str]
    holiday_pay_year_required: bool = False


class PayrollRunLineResponse(BaseModel):
    id: int
    employee_id: int
    employment_id: int | None
    employee_name: str
    fnr_masked: str
    skattekort_type: str
    skattekort_tabell: str | None
    skattekort_prosent: Decimal | None
    base_salary: Decimal
    bonus: Decimal
    other_taxable: Decimal
    vacation_deduction: Decimal
    holiday_pay_payout: Decimal
    holiday_pay_prior_year_part: Decimal | None = None
    holiday_pay_same_year_part: Decimal | None = None
    requires_holiday_pay_year_choice: bool = False
    travel_tax_free: Decimal
    travel_taxable: Decimal
    net_deduction: Decimal
    taxable_benefits: Decimal
    garnishment_deduction: Decimal
    gross_salary: Decimal
    forskuddstrekk: Decimal
    extra_forskuddstrekk: Decimal
    extra_tax_override_amount: Decimal | None = None
    extra_tax_override_min_percent: Decimal | None = None
    target_forskuddstrekk_override: Decimal | None = None
    net_pay: Decimal
    feriepenger_basis: Decimal
    feriepenger_rate: Decimal
    feriepenger_accrued: Decimal
    aga_basis: Decimal
    aga_amount: Decimal
    aga_feriepenger_accrued: Decimal
    otp_basis: Decimal
    otp_amount: Decimal
    has_payslip_pdf: bool
    variable_lines: list[PayrollVariableLineResponse]
    benefit_lines: list[PayrollRunBenefitLineResponse]
    deduction_lines: list[PayrollRunDeductionLineResponse]


class PayrollRunPaymentItemStatusResponse(BaseModel):
    account_number: str
    run_amount: Decimal
    remaining_amount: Decimal
    account_balance: Decimal
    status: str


class PayrollRunPaymentStatusResponse(BaseModel):
    net_salary: PayrollRunPaymentItemStatusResponse
    forskuddstrekk: PayrollRunPaymentItemStatusResponse
    aga: PayrollRunPaymentItemStatusResponse
    open_count: int
    all_settled: bool


class PayrollRunResponse(BaseModel):
    id: int
    year: int
    month: int
    period: str
    payday: date
    status: str
    is_june_settlement: bool
    halv_skatt: bool
    aga_zone: str
    aga_beregningsregel: str
    aga_rate: Decimal
    otp_rate: Decimal
    forskuddstrekk_due_date: date
    aga_due_date: date
    skatteetaten_payment_account: str
    total_gross: Decimal
    total_holiday_pay_payout: Decimal
    total_vacation_deduction: Decimal
    total_forskuddstrekk: Decimal
    total_net: Decimal
    total_aga: Decimal
    total_feriepenger_accrued: Decimal
    total_aga_feriepenger_accrued: Decimal
    total_otp: Decimal
    total_travel_tax_free: Decimal
    total_travel_taxable: Decimal
    total_net_deduction: Decimal
    total_taxable_benefits: Decimal
    total_garnishment_deduction: Decimal
    transaction_pk: int | None
    reversal_transaction_pk: int | None
    reversal_reason: str | None
    created_at: datetime
    posted_at: datetime | None
    reversed_at: datetime | None
    lines: list[PayrollRunLineResponse]
    travel_claims: list[LinkedTravelClaimResponse]
    payment_status: PayrollRunPaymentStatusResponse | None = None
    warnings: list[str] = Field(default_factory=list)
    holiday_pay_year_required: bool = False


class ReversePayrollRunRequest(BaseModel):
    reason: str = Field(max_length=1000)


class LinkEmployeeUserRequest(BaseModel):
    user_id: int | None = None
