"""Pydantic request and response schemas for A-melding (A02/A03/A07) & Sammenstilling."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from .lonn_schemas import _BOUNDED_INPUT_STR


class AmeldingSubmissionResponse(BaseModel):
    id: int
    year: int
    month: int
    period: str
    status: str
    idempotency_key: str
    forsendelses_id: str | None
    dialog_id: str | None
    is_replacement: bool
    opplysningspliktig_orgnr: str
    virksomhet_orgnr: str
    total_gross: Decimal
    total_forskuddstrekk: Decimal
    total_aga: Decimal
    total_aga_basis: Decimal
    employee_count: int
    a03_status_code: str | None
    a03_messages: list[dict[str, Any]] | None
    betaling_kontonummer: str | None
    forskuddstrekk_kid: str | None
    forskuddstrekk_forfall: date | None
    aga_kid: str | None
    aga_forfall: date | None
    error_message: str | None
    filed_elsewhere_on: date | None = None
    filed_elsewhere_source: str | None = None
    filed_elsewhere_note: str | None = None
    withdrawn_at: datetime | None = None
    created_at: datetime
    submitted_at: datetime | None
    confirmed_at: datetime | None


class AmeldingOverviewResponse(BaseModel):
    company_id: int
    amelding_available: bool
    systembruker_amelding_klar: bool
    systembruker_avstemming_klar: bool
    skatteetaten_payment_account: str
    submissions: list[AmeldingSubmissionResponse]


class AmeldingFindingResponse(BaseModel):
    code: str
    blocking: bool
    message: str


class AmeldingArbeidsforholdResponse(BaseModel):
    arbeidsforhold_id: str
    employment_type: str
    start_date: date
    end_date: date | None
    end_reason: str | None
    occupation_code: str | None
    fte_percent: Decimal
    hours_per_week: Decimal
    remuneration_type: str
    working_time_scheme: str


class AmeldingInntektResponse(BaseModel):
    beskrivelse: str
    beloep: Decimal
    utloeser_arbeidsgiveravgift: bool
    inngaar_i_feriepengegrunnlag: bool
    trekkpliktig: bool
    fordel: str = "kontantytelse"
    antall: Decimal | None = None


class AmeldingRecipientResponse(BaseModel):
    employee_id: int
    full_name: str
    fnr_masked: str
    arbeidsforhold: list[AmeldingArbeidsforholdResponse]
    inntekter: list[AmeldingInntektResponse]
    forskuddstrekk: Decimal
    gross_total: Decimal
    holiday_pay_payout: Decimal
    otp_amount: Decimal


class AmeldingAgaLineResponse(BaseModel):
    sone: str
    beregningsregel: str
    sats: Decimal
    avgiftsgrunnlag: Decimal
    beregnet_avgift: Decimal


class AmeldingPreviewResponse(BaseModel):
    company_id: int
    company_name: str
    year: int
    month: int
    period: str
    opplysningspliktig_orgnr: str | None
    virksomhet_orgnr: str | None
    run_ids: list[int]
    submittable: bool
    inntektsmottakere: list[AmeldingRecipientResponse]
    arbeidsgiveravgift: list[AmeldingAgaLineResponse]
    nav_refund_aga_basis: Decimal
    nav_refund_aga_amount: Decimal
    total_gross: Decimal
    total_forskuddstrekk: Decimal
    total_aga_basis: Decimal
    total_aga: Decimal
    total_otp: Decimal
    expected_forskuddstrekk_due_date: date | None
    expected_aga_due_date: date
    payment_account: str
    findings: list[AmeldingFindingResponse]


class SubmitAmeldingRequest(BaseModel):
    year: int | _BOUNDED_INPUT_STR
    month: int | _BOUNDED_INPUT_STR


class RecordAmeldingElsewhereRequest(BaseModel):
    # User-typed dates and Norwegian decimals are parsed in the route handler so
    # typos, thousand spaces, commas, or negative amounts return localized 422
    # domain refusals (WARNING) instead of raw Pydantic 422s logged at ERROR.
    year: int | _BOUNDED_INPUT_STR
    month: int | _BOUNDED_INPUT_STR
    filed_on: date | _BOUNDED_INPUT_STR
    total_gross: Decimal | _BOUNDED_INPUT_STR | None = None
    total_forskuddstrekk: Decimal | _BOUNDED_INPUT_STR | None = None
    total_aga: Decimal | _BOUNDED_INPUT_STR | None = None
    external_meldings_id: str | None = Field(default=None, max_length=128)
    note: str | None = Field(default=None, max_length=500)


class WithdrawAmeldingElsewhereRequest(BaseModel):
    """Optional confirmation or external ``meldingsId`` when withdrawing ``annet_program``."""

    replacement_meldings_id: str | None = Field(default=None, max_length=128)
    confirm_not_filed_at_skatteetaten: bool = False


class FetchA07Request(BaseModel):
    year: int | _BOUNDED_INPUT_STR
    month_from: int | _BOUNDED_INPUT_STR = 1
    month_to: int | _BOUNDED_INPUT_STR = 12


class ImportA07FetchRequest(BaseModel):
    year: int | _BOUNDED_INPUT_STR
    month_from: int | _BOUNDED_INPUT_STR = 1
    month_to: int | _BOUNDED_INPUT_STR = 12
    save_reconciliation: bool = True
    import_ytd_payroll: bool = False
    dry_run: bool = True


class A07ImportEmploymentResponse(BaseModel):
    arbeidsforhold_id: str
    employment_type: str
    start_date: date
    end_date: date | None
    occupation_code: str | None
    fte_percent: Decimal
    hours_per_week: Decimal
    action: str


class A07ImportRecipientResponse(BaseModel):
    fnr_masked: str
    full_name: str
    action: str
    employee_id: int | None
    employments: list[A07ImportEmploymentResponse]
    new_employments_count: int
    gross_total: Decimal
    feriepenger_basis: Decimal
    forskuddstrekk: Decimal
    otp_amount: Decimal


class A07ImportResponse(BaseModel):
    company_id: int
    source: str
    dry_run: bool
    a07_reference: str | None
    opplysningspliktig_orgnr: str | None
    virksomhet_orgnr: str | None
    aga_zone: str | None
    year: int | None
    month_from: int | None
    month_to: int | None
    will_update_settings: bool
    settings_updated: bool
    employees_created: int
    employees_existing: int
    employments_created: int
    employments_existing: int
    invalid_recipients_skipped: int
    sum_gross: Decimal
    sum_forskuddstrekk: Decimal
    sum_aga: Decimal
    sum_aga_basis: Decimal
    existing_salary_in_ledger: Decimal
    ledger_already_has_salary: bool
    ytd_payroll_imported: bool
    payroll_run_id: int | None
    voucher_number: str | None
    reconciliation_id: int | None
    warnings: list[str]
    recipients: list[A07ImportRecipientResponse]


class ReconciliationResponse(BaseModel):
    year: int
    month_from: int
    month_to: int
    source: str
    a07_reference: str | None
    fetched_at: datetime | None
    reported_gross: Decimal
    reported_forskuddstrekk: Decimal
    reported_aga: Decimal
    reported_aga_basis: Decimal
    ledger_5000: Decimal
    ledger_2600: Decimal
    ledger_2770: Decimal
    diff_gross: Decimal
    diff_forskuddstrekk: Decimal
    diff_aga: Decimal
    is_balanced: bool
    discrepancies: list[str]
    confirmed_months: list[str] = Field(default_factory=list)
    synced_external_count: int = 0


class SammenstillingEmployeeResponse(BaseModel):
    employee_id: int
    employee_name: str
    employee_number: str | None
    fnr_masked: str
    total_gross: Decimal
    total_holiday_pay_payout: Decimal
    total_vacation_deduction: Decimal
    total_forskuddstrekk: Decimal
    total_feriepenger_basis: Decimal
    total_feriepenger_accrued: Decimal
    total_otp: Decimal
    months_paid: int


class SammenstillingListResponse(BaseModel):
    company_id: int
    year: int
    employees: list[SammenstillingEmployeeResponse]
