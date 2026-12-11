"""Payroll (lønn) endpoints: settings, employees, employments, tax cards, runs, payslips.

2026 Norwegian Forskuddstrekk Reform («Fremtidens innkreving», effective 2026-01-01):
mandatory ``1950 Skattetrekkskonto`` is abolished. Withholding tax (forskuddstrekk)
is booked on ``2600`` and paid directly to Skatteetaten (``7694 05 24802``) at latest
the next Norwegian business day after payday.

Security and GDPR boundaries:
- Employee ``fnr`` is accepted on creation, encrypted at rest with Fernet, and
  NEVER returned in plaintext from any route in this module (only ``fnr_masked``).
- Rule 5 (no payee bank accounts for agent keys): ``POST /lonn/ansatte`` and
  ``PATCH /lonn/ansatte/{employee_id}`` refuse with 403 ``not_for_agent_keys`` if
  an agent key attempts to set or change ``bank_account``.
- Posting and reversing payroll runs require ``post`` scope (``key_post``).
- Fetching electronic tax cards from Skatteetaten requires ``key_send`` (always
  held for human approval when called by an agent key).
- Payslip PDFs NEVER print ``fnr`` and are NEVER password-protected with ``fnr``.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_PREVIEW,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_post,
    key_send,
    key_write,
)
from myntos.api.files import file_response
from myntos.core.clock import utc_now
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.errors import NotForAgentKeysError
from myntos.domain.lonn import aga, feriepenger, nav_refund, pii, service
from myntos.domain.lonn.errors import InvalidPayrollDataError
from myntos.domain.lonn.models import (
    CustomPayCode,
    Employee,
    EmployeeBenefit,
    EmployeeDeduction,
    Employment,
    NavRefundClaim,
    PayrollRun,
    PayrollRunLine,
    PayrollSettings,
)
from myntos.integrations.altinn import systemregister

router = APIRouter(tags=["lonn"])


# --- Response schemas -------------------------------------------------------------------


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
    updated_at: datetime


_BOUNDED_INPUT_STR = Annotated[str, Field(max_length=64)]
_OTP_RATE_ERROR = "OTP-sats må være mellom 0 % og 25 % (0.00 til 0.25)"


class UpdatePayrollSettingsRequest(BaseModel):
    underenhet_orgnr: str | None = Field(default=None, max_length=16)
    aga_zone: str = Field(default="1", max_length=8)
    aga_beregningsregel: str = Field(default="generelleNaeringer", max_length=32)
    default_feriepenger_rate: Decimal = Field(default=feriepenger.RATE_FIVE_WEEKS)
    otp_rate: Decimal | _BOUNDED_INPUT_STR = Field(default=Decimal("0.0200"))
    otp_provider_name: str | None = Field(default=None, max_length=128)
    otp_provider_orgnr: str | None = Field(default=None, max_length=16)
    default_payday_day: int = Field(default=25, ge=1, le=31)
    show_manual_tax_withholding: bool | None = None


class EmploymentResponse(BaseModel):
    id: int
    employee_id: int
    arbeidsforhold_id: str
    employment_type: str
    start_date: date
    end_date: date | None
    end_reason: str | None
    occupation_code: str
    fte_percent: Decimal
    hours_per_week: Decimal
    salary_type: str
    monthly_salary: Decimal
    remuneration_type: str
    working_time_scheme: str
    is_primary: bool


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


class CreateEmployeeRequest(BaseModel):
    full_name: str = Field(min_length=1, max_length=255)
    fnr: str = Field(min_length=11, max_length=20)
    employee_number: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=255)
    bank_account: str | None = Field(default=None, max_length=20)
    birth_date: date | None = None
    address_line: str | None = Field(default=None, max_length=255)
    postal_code: str | None = Field(default=None, max_length=16)
    city: str | None = Field(default=None, max_length=128)
    country_code: str = Field(default="NO", max_length=4)
    feriepenger_rate: Decimal | None = None
    extra_tax_amount: Decimal | _BOUNDED_INPUT_STR | None = None
    extra_tax_min_percent: Decimal | _BOUNDED_INPUT_STR | None = None


class UpdateEmployeeRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=255)
    employee_number: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=255)
    bank_account: str | None = Field(default=None, max_length=20)
    birth_date: date | None = None
    address_line: str | None = Field(default=None, max_length=255)
    postal_code: str | None = Field(default=None, max_length=16)
    city: str | None = Field(default=None, max_length=128)
    country_code: str | None = Field(default=None, max_length=4)
    feriepenger_rate: Decimal | None = None
    clear_feriepenger_rate: bool = False
    extra_tax_amount: Decimal | _BOUNDED_INPUT_STR | None = None
    clear_extra_tax_amount: bool = False
    extra_tax_min_percent: Decimal | _BOUNDED_INPUT_STR | None = None
    clear_extra_tax_min_percent: bool = False
    is_active: bool | None = None


class ManualSkattekortRequest(BaseModel):
    skattekort_type: str = Field(max_length=32)
    year: int = Field(ge=2020, le=2100)
    tabellnummer: str | None = Field(default=None, max_length=16)
    prosent: Decimal | None = None
    frikort_belop: Decimal | None = None
    frikort_brukt: Decimal | None = None


class FetchSkattekortRequest(BaseModel):
    year: int = Field(ge=2020, le=2100)
    employee_ids: list[int] | None = None


class FetchSkattekortResponse(BaseModel):
    year: int
    updated_count: int
    employees: list[EmployeeResponse]


_DECIMAL_SPACES_RE = re.compile(r"[\s\u00a0\u2009\u202f]+")
_STRICT_DECIMAL_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
_DOT_THOUSANDS_RE = re.compile(r"^[+-]?\d{1,3}(?:\.\d{3})+$")
_COMMA_THOUSANDS_RE = re.compile(r"^[+-]?\d{1,3}(?:,\d{3})+$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MAX_EMPLOYMENT_DECIMAL_ABS = Decimal("999999999999.99")

_MONTHLY_SALARY_ERROR = "oppgi en gyldig fast månedslønn (skriv 0 ved ren timelønn)"
_FTE_PERCENT_ERROR = "oppgi en gyldig stillingsprosent mellom 0 og 100"
_HOURS_PER_WEEK_ERROR = "oppgi et gyldig antall timer per uke for 100 % stilling"
_START_DATE_ERROR = "oppgi en gyldig startdato (ÅÅÅÅ-MM-DD)"
_END_DATE_ERROR = "oppgi en gyldig sluttdato (ÅÅÅÅ-MM-DD)"
_PAYDAY_DATE_ERROR = "oppgi en gyldig utbetalingsdato (ÅÅÅÅ-MM-DD)"
_AMOUNT_ERROR = "oppgi et gyldig beløp i kroner"
_EXTRA_TAX_AMOUNT_ERROR = "oppgi et gyldig ekstra skattetrekk i kroner (0 eller høyere)"
_EXTRA_TAX_PERCENT_ERROR = "oppgi en gyldig minimum skatteprosent mellom 0 og 100"
_TARGET_TAX_ERROR = "oppgi et gyldig skattetrekk i kroner (0 eller høyere)"


def _parse_employment_decimal(raw: Decimal | str, *, error_message: str) -> Decimal:
    """Parse a user-typed or canonical decimal into a finite ``Decimal``.

    Accepts standard decimals as well as Norwegian spacing and comma formats
    (e.g. ``"55 000"``, ``"55 000,50"``, ``"55.000,50"``). Blank or malformed
    strings raise ``InvalidPayrollDataError`` so form mistakes return localized
    422 refusals (WARNING) instead of raw Pydantic 422s logged at ERROR.
    """
    if isinstance(raw, Decimal):
        if not raw.is_finite() or abs(raw) > _MAX_EMPLOYMENT_DECIMAL_ABS:
            raise InvalidPayrollDataError(error_message)
        return raw

    text = _DECIMAL_SPACES_RE.sub("", raw).replace("\u2212", "-")
    if not text:
        raise InvalidPayrollDataError(error_message)
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            if text.count(",") != 1:
                raise InvalidPayrollDataError(error_message)
            int_part, frac_part = text.split(",", 1)
            if not _DOT_THOUSANDS_RE.match(int_part) or not frac_part.isdigit():
                raise InvalidPayrollDataError(error_message)
            text = f"{int_part.replace('.', '')}.{frac_part}"
        else:
            if text.count(".") != 1:
                raise InvalidPayrollDataError(error_message)
            int_part, frac_part = text.split(".", 1)
            if not _COMMA_THOUSANDS_RE.match(int_part) or not frac_part.isdigit():
                raise InvalidPayrollDataError(error_message)
            text = f"{int_part.replace(',', '')}.{frac_part}"
    elif "," in text:
        if text.count(",") != 1:
            raise InvalidPayrollDataError(error_message)
        text = text.replace(",", ".")

    if not _STRICT_DECIMAL_RE.match(text):
        raise InvalidPayrollDataError(error_message)
    try:
        parsed = Decimal(text)
    except InvalidOperation as err:
        raise InvalidPayrollDataError(error_message) from err
    if not parsed.is_finite() or abs(parsed) > _MAX_EMPLOYMENT_DECIMAL_ABS:
        raise InvalidPayrollDataError(error_message)
    return parsed


def _parse_employment_date(raw: date | str, *, error_message: str) -> date:
    """Parse an ISO calendar date (``YYYY-MM-DD``) or raise ``InvalidPayrollDataError``."""
    if isinstance(raw, date):
        return raw
    cleaned = raw.strip()
    if not _ISO_DATE_RE.match(cleaned):
        raise InvalidPayrollDataError(error_message)
    try:
        return date.fromisoformat(cleaned)
    except ValueError as err:
        raise InvalidPayrollDataError(error_message) from err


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
    occupation_code: str = Field(default="1120105", max_length=16)
    fte_percent: Decimal | _BOUNDED_INPUT_STR = Field(default=Decimal("100.00"))
    hours_per_week: Decimal | _BOUNDED_INPUT_STR = Field(default=Decimal("37.50"))
    salary_type: str = Field(default="fastloenn", max_length=32)
    remuneration_type: str = Field(default="fastloenn", max_length=32)
    working_time_scheme: str = Field(default="ikkeSkift", max_length=32)
    is_primary: bool = True


class UpdateEmploymentRequest(BaseModel):
    start_date: date | _BOUNDED_INPUT_STR | None = None
    monthly_salary: Decimal | _BOUNDED_INPUT_STR | None = None
    fte_percent: Decimal | _BOUNDED_INPUT_STR | None = None
    hours_per_week: Decimal | _BOUNDED_INPUT_STR | None = None
    occupation_code: str | None = Field(default=None, max_length=16)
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
    extra_tax_amount: Decimal | _BOUNDED_INPUT_STR | None = None
    extra_tax_min_percent: Decimal | _BOUNDED_INPUT_STR | None = None
    clear_extra_tax_amount_override: bool = False
    clear_extra_tax_min_percent_override: bool = False
    target_forskuddstrekk: Decimal | _BOUNDED_INPUT_STR | None = None
    clear_target_forskuddstrekk_override: bool = False


class UpdatePayrollRunDraftRequest(BaseModel):
    """Partial update payload for an unposted ``utkast`` payroll run."""

    payday: date | _BOUNDED_INPUT_STR | None = None
    is_june_settlement: bool | None = None
    halv_skatt: bool | None = None
    overrides: list[PayrollDraftLineOverrideRequest] | None = None
    variable_lines: list[PayrollVariableLineRequest] | None = None
    travel_claim_ids: list[int] | None = None


class PayrollVariableLineRequest(BaseModel):
    employee_id: int
    kind: str = Field(default="", max_length=24)
    description: str = Field(default="", max_length=255)
    hours: Decimal | None = None
    rate: Decimal | None = None
    amount: Decimal | None = None
    feriepenger_eligible: bool | None = None
    is_net_deduction: bool = False
    pay_code_id: int | None = None
    gl_account: str | None = Field(default=None, max_length=32)
    aga_liable: bool | None = None
    taxable: bool | None = None
    amelding_beskrivelse: str | None = Field(default=None, max_length=64)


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
    year: int = Field(ge=2020, le=2100)
    month: int = Field(ge=1, le=12)
    payday: date | _BOUNDED_INPUT_STR | None = None
    is_june_settlement: bool = False
    halv_skatt: bool = False
    overrides: list[PayrollLineOverrideRequest] = Field(default_factory=list)
    variable_lines: list[PayrollVariableLineRequest] = Field(default_factory=list)
    travel_claim_ids: list[int] = Field(default_factory=list)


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


class ReversePayrollRunRequest(BaseModel):
    reason: str = Field(min_length=5, max_length=1000)


class CreateNavRefundRequest(BaseModel):
    employee_id: int
    kind: str = Field(max_length=24)
    period_from: date
    period_to: date
    refund_amount: Decimal
    feriepenger_refund_amount: Decimal = Decimal("0.00")
    aga_rate: Decimal | None = None
    aga_refund_amount: Decimal | None = None
    booked_date: date | None = None
    reference: str | None = Field(default=None, max_length=128)
    note: str | None = Field(default=None, max_length=500)


class MarkNavRefundPaidRequest(BaseModel):
    paid_date: date
    payment_account_code: str = Field(default="1920", max_length=16)


class ReverseNavRefundRequest(BaseModel):
    reason: str = Field(min_length=5, max_length=4000)


class NavRefundClaimResponse(BaseModel):
    id: int
    employee_id: int
    employee_name: str
    fnr_masked: str
    kind: str
    period_from: date
    period_to: date
    booked_date: date
    paid_date: date | None
    refund_amount: Decimal
    feriepenger_refund_amount: Decimal
    total_refund_amount: Decimal
    aga_rate: Decimal
    aga_refund_amount: Decimal
    status: str
    accrual_voucher_id: int | None
    payout_voucher_id: int | None
    reversed_by_voucher_id: int | None
    payout_reversal_voucher_id: int | None
    reference: str | None
    note: str | None
    created_at: datetime


class NavRefundListResponse(BaseModel):
    outstanding_receivable: Decimal
    received_ytd: Decimal
    total_aga_reduction: Decimal
    claims: list[NavRefundClaimResponse]


class LinkEmployeeUserRequest(BaseModel):
    user_id: int | None = None


class EmployeeBenefitResponse(BaseModel):
    id: int
    company_id: int
    employee_id: int
    employee_name: str
    fnr_masked: str
    benefit_kind: str
    description: str
    monthly_taxable_value: Decimal
    car_list_price: Decimal | None
    car_first_reg_year: int | None
    active: bool
    start_date: date
    end_date: date | None
    created_at: datetime
    updated_at: datetime


class CreateEmployeeBenefitRequest(BaseModel):
    employee_id: int
    benefit_kind: str = Field(max_length=24)
    description: str = Field(min_length=1, max_length=255)
    monthly_taxable_value: Decimal | None = None
    car_list_price: Decimal | None = None
    car_first_reg_year: int | None = Field(default=None, ge=1950, le=2100)
    active: bool = True
    start_date: date
    end_date: date | None = None


class UpdateEmployeeBenefitRequest(BaseModel):
    description: str | None = Field(default=None, min_length=1, max_length=255)
    monthly_taxable_value: Decimal | None = None
    car_list_price: Decimal | None = None
    car_first_reg_year: int | None = Field(default=None, ge=1950, le=2100)
    recalculate_value: bool = False
    year: int | None = Field(default=None, ge=2020, le=2100)
    active: bool | None = None
    start_date: date | None = None
    end_date: date | None = None
    clear_end_date: bool = False


class EmployeeDeductionResponse(BaseModel):
    id: int
    company_id: int
    employee_id: int
    employee_name: str
    fnr_masked: str
    deduction_kind: str
    creditor_name: str
    creditor_account: str | None
    kid: str | None
    monthly_amount: Decimal | None
    percent_of_gross: Decimal | None
    total_debt_amount: Decimal | None
    deducted_so_far: Decimal
    remaining_debt: Decimal | None
    active: bool
    start_date: date
    end_date: date | None
    created_at: datetime
    updated_at: datetime


class CreateEmployeeDeductionRequest(BaseModel):
    employee_id: int
    deduction_kind: str = Field(max_length=24)
    creditor_name: str = Field(min_length=1, max_length=255)
    creditor_account: str | None = Field(default=None, max_length=20)
    kid: str | None = Field(default=None, max_length=32)
    monthly_amount: Decimal | None = None
    percent_of_gross: Decimal | None = None
    total_debt_amount: Decimal | None = None
    deducted_so_far: Decimal = Decimal("0.00")
    active: bool = True
    start_date: date
    end_date: date | None = None


class UpdateEmployeeDeductionRequest(BaseModel):
    creditor_name: str | None = Field(default=None, min_length=1, max_length=255)
    creditor_account: str | None = Field(default=None, max_length=20)
    kid: str | None = Field(default=None, max_length=32)
    monthly_amount: Decimal | None = None
    percent_of_gross: Decimal | None = None
    total_debt_amount: Decimal | None = None
    deducted_so_far: Decimal | None = None
    active: bool | None = None
    start_date: date | None = None
    end_date: date | None = None
    clear_end_date: bool = False


class CustomPayCodeResponse(BaseModel):
    id: int
    company_id: int
    code: str
    name: str
    category: str
    gl_account: str
    aga_liable: bool
    feriepenger_eligible: bool
    taxable: bool
    amelding_beskrivelse: str
    active: bool
    created_at: datetime
    updated_at: datetime


class CreateCustomPayCodeRequest(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=120)
    category: str = Field(max_length=24)
    gl_account: str = Field(min_length=4, max_length=32)
    aga_liable: bool | None = None
    feriepenger_eligible: bool | None = None
    taxable: bool = True
    amelding_beskrivelse: str | None = Field(default=None, max_length=64)
    active: bool = True


class UpdateCustomPayCodeRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    category: str | None = Field(default=None, max_length=24)
    gl_account: str | None = Field(default=None, min_length=4, max_length=32)
    aga_liable: bool | None = None
    feriepenger_eligible: bool | None = None
    taxable: bool | None = None
    amelding_beskrivelse: str | None = Field(default=None, max_length=64)
    active: bool | None = None


# --- Serializers ------------------------------------------------------------------------


def _employment_response(row: Employment) -> EmploymentResponse:
    return EmploymentResponse(
        id=row.id,
        employee_id=row.employee_id,
        arbeidsforhold_id=row.arbeidsforhold_id,
        employment_type=row.employment_type,
        start_date=row.start_date,
        end_date=row.end_date,
        end_reason=row.end_reason,
        occupation_code=row.occupation_code,
        fte_percent=row.fte_percent,
        hours_per_week=row.hours_per_week,
        salary_type=row.salary_type,
        monthly_salary=row.monthly_salary,
        remuneration_type=row.remuneration_type,
        working_time_scheme=row.working_time_scheme,
        is_primary=row.is_primary,
    )


def _employee_response(emp: Employee) -> EmployeeResponse:
    return EmployeeResponse(
        id=emp.id,
        user_id=emp.user_id,
        employee_number=emp.employee_number,
        full_name=emp.full_name,
        email=emp.email,
        bank_account=emp.bank_account,
        fnr_masked=emp.fnr_masked,
        birth_date=emp.birth_date,
        address_line=emp.address_line,
        postal_code=emp.postal_code,
        city=emp.city,
        country_code=emp.country_code,
        feriepenger_rate=emp.feriepenger_rate,
        skattekort_type=emp.skattekort_type,
        skattekort_year=emp.skattekort_year,
        skattekort_tabell=emp.skattekort_tabell,
        skattekort_prosent=emp.skattekort_prosent,
        skattekort_frikort_belop=emp.skattekort_frikort_belop,
        skattekort_frikort_brukt=emp.skattekort_frikort_brukt,
        skattekort_source=emp.skattekort_source,
        skattekort_fetched_at=emp.skattekort_fetched_at,
        extra_tax_amount=emp.extra_tax_amount,
        extra_tax_min_percent=emp.extra_tax_min_percent,
        is_active=emp.is_active,
        employments=[_employment_response(e) for e in emp.employments],
    )


def _linked_claim_response(item: service.LinkedTravelClaimInfo) -> LinkedTravelClaimResponse:
    return LinkedTravelClaimResponse(
        id=item.id,
        claim_number=item.claim_number,
        claim_type=item.claim_type,
        status=item.status,
        employee_id=item.employee_id,
        claimant_name=item.claimant_name,
        title=item.title,
        total_amount=item.total_amount,
        tax_free_amount=item.tax_free_amount,
        taxable_amount=item.taxable_amount,
        is_booked=item.is_booked,
    )


def _nav_refund_response(row: NavRefundClaim) -> NavRefundClaimResponse:
    return NavRefundClaimResponse(
        id=row.id,
        employee_id=row.employee_id,
        employee_name=row.employee.full_name if row.employee else "",
        fnr_masked=row.employee.fnr_masked if row.employee else "****** *****",
        kind=row.kind,
        period_from=row.period_from,
        period_to=row.period_to,
        booked_date=row.booked_date,
        paid_date=row.paid_date,
        refund_amount=row.refund_amount,
        feriepenger_refund_amount=row.feriepenger_refund_amount,
        total_refund_amount=row.refund_amount + row.feriepenger_refund_amount,
        aga_rate=row.aga_rate,
        aga_refund_amount=row.aga_refund_amount,
        status=row.status,
        accrual_voucher_id=row.accrual_voucher_id,
        payout_voucher_id=row.payout_voucher_id,
        reversed_by_voucher_id=row.reversed_by_voucher_id,
        payout_reversal_voucher_id=row.payout_reversal_voucher_id,
        reference=row.reference,
        note=row.note,
        created_at=row.created_at,
    )


def _benefit_response(row: EmployeeBenefit, *, year: int | None = None) -> EmployeeBenefitResponse:
    return EmployeeBenefitResponse(
        id=row.id,
        company_id=row.company_id,
        employee_id=row.employee_id,
        employee_name=row.employee.full_name if row.employee else "",
        fnr_masked=row.employee.fnr_masked if row.employee else "****** *****",
        benefit_kind=row.benefit_kind,
        description=row.description,
        monthly_taxable_value=service.effective_benefit_monthly_value(row, year=year),
        car_list_price=row.car_list_price,
        car_first_reg_year=row.car_first_reg_year,
        active=row.active,
        start_date=row.start_date,
        end_date=row.end_date,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _deduction_response(row: EmployeeDeduction) -> EmployeeDeductionResponse:
    remaining = (
        max(Decimal("0.00"), row.total_debt_amount - row.deducted_so_far)
        if row.total_debt_amount is not None
        else None
    )
    return EmployeeDeductionResponse(
        id=row.id,
        company_id=row.company_id,
        employee_id=row.employee_id,
        employee_name=row.employee.full_name if row.employee else "",
        fnr_masked=row.employee.fnr_masked if row.employee else "****** *****",
        deduction_kind=row.deduction_kind,
        creditor_name=row.creditor_name,
        creditor_account=row.creditor_account,
        kid=row.kid,
        monthly_amount=row.monthly_amount,
        percent_of_gross=row.percent_of_gross,
        total_debt_amount=row.total_debt_amount,
        deducted_so_far=row.deducted_so_far,
        remaining_debt=remaining,
        active=row.active,
        start_date=row.start_date,
        end_date=row.end_date,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _pay_code_response(row: CustomPayCode) -> CustomPayCodeResponse:
    return CustomPayCodeResponse(
        id=row.id,
        company_id=row.company_id,
        code=row.code,
        name=row.name,
        category=row.category,
        gl_account=row.gl_account,
        aga_liable=row.aga_liable,
        feriepenger_eligible=row.feriepenger_eligible,
        taxable=row.taxable,
        amelding_beskrivelse=row.amelding_beskrivelse,
        active=row.active,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _run_line_response(line: PayrollRunLine) -> PayrollRunLineResponse:
    return PayrollRunLineResponse(
        id=line.id,
        employee_id=line.employee_id,
        employment_id=line.employment_id,
        employee_name=line.employee_name,
        fnr_masked=line.employee.fnr_masked if line.employee else "****** *****",
        skattekort_type=line.skattekort_type,
        skattekort_tabell=line.skattekort_tabell,
        skattekort_prosent=line.skattekort_prosent,
        base_salary=line.base_salary,
        bonus=line.bonus,
        other_taxable=line.other_taxable,
        vacation_deduction=line.vacation_deduction,
        holiday_pay_payout=line.holiday_pay_payout,
        travel_tax_free=line.travel_tax_free,
        travel_taxable=line.travel_taxable,
        net_deduction=line.net_deduction,
        taxable_benefits=line.taxable_benefits,
        garnishment_deduction=line.garnishment_deduction,
        gross_salary=line.gross_salary,
        forskuddstrekk=line.forskuddstrekk,
        extra_forskuddstrekk=line.extra_forskuddstrekk,
        extra_tax_override_amount=line.extra_tax_override_amount,
        extra_tax_override_min_percent=line.extra_tax_override_min_percent,
        target_forskuddstrekk_override=line.target_forskuddstrekk_override,
        net_pay=line.net_pay,
        feriepenger_basis=line.feriepenger_basis,
        feriepenger_rate=line.feriepenger_rate,
        feriepenger_accrued=line.feriepenger_accrued,
        aga_basis=line.aga_basis,
        aga_amount=line.aga_amount,
        aga_feriepenger_accrued=line.aga_feriepenger_accrued,
        otp_basis=line.otp_basis,
        otp_amount=line.otp_amount,
        has_payslip_pdf=line.payslip_storage_key is not None,
        variable_lines=[
            PayrollVariableLineResponse(
                id=vl.id,
                employee_id=vl.employee_id,
                kind=vl.kind,
                description=vl.description,
                hours=vl.hours,
                rate=vl.rate,
                amount=vl.amount,
                feriepenger_eligible=vl.feriepenger_eligible,
                is_net_deduction=vl.is_net_deduction,
                pay_code_id=vl.pay_code_id,
                gl_account=vl.gl_account,
                aga_liable=vl.aga_liable,
                taxable=vl.taxable,
                amelding_beskrivelse=vl.amelding_beskrivelse,
            )
            for vl in line.variable_lines
        ],
        benefit_lines=[
            PayrollRunBenefitLineResponse(
                id=bl.id,
                benefit_id=bl.benefit_id,
                benefit_kind=bl.benefit_kind,
                description=bl.description,
                gl_account=bl.gl_account,
                taxable_value=bl.taxable_value,
            )
            for bl in line.benefit_lines
        ],
        deduction_lines=[
            PayrollRunDeductionLineResponse(
                id=dl.id,
                deduction_id=dl.deduction_id,
                deduction_kind=dl.deduction_kind,
                creditor_name=dl.creditor_name,
                gl_account=dl.gl_account,
                amount=dl.amount,
            )
            for dl in line.deduction_lines
        ],
    )


def _run_response(
    run: PayrollRun,
    *,
    travel_claims: list[service.LinkedTravelClaimInfo] | None = None,
) -> PayrollRunResponse:
    return PayrollRunResponse(
        id=run.id,
        year=run.year,
        month=run.month,
        period=run.period,
        payday=run.payday,
        status=run.status,
        is_june_settlement=run.is_june_settlement,
        halv_skatt=run.halv_skatt,
        aga_zone=run.aga_zone,
        aga_beregningsregel=run.aga_beregningsregel,
        aga_rate=run.aga_rate,
        otp_rate=run.otp_rate,
        forskuddstrekk_due_date=aga.forskuddstrekk_due_date(run.payday),
        aga_due_date=aga.bimonthly_aga_due_date(run.year, run.month),
        skatteetaten_payment_account=aga.SKATTEETATEN_PAYMENT_ACCOUNT,
        total_gross=run.total_gross,
        total_holiday_pay_payout=run.total_holiday_pay_payout,
        total_vacation_deduction=run.total_vacation_deduction,
        total_forskuddstrekk=run.total_forskuddstrekk,
        total_net=run.total_net,
        total_aga=run.total_aga,
        total_feriepenger_accrued=run.total_feriepenger_accrued,
        total_aga_feriepenger_accrued=run.total_aga_feriepenger_accrued,
        total_otp=run.total_otp,
        total_travel_tax_free=run.total_travel_tax_free,
        total_travel_taxable=run.total_travel_taxable,
        total_net_deduction=run.total_net_deduction,
        total_taxable_benefits=run.total_taxable_benefits,
        total_garnishment_deduction=run.total_garnishment_deduction,
        transaction_pk=run.transaction_pk,
        reversal_transaction_pk=run.reversal_transaction_pk,
        reversal_reason=run.reversal_reason,
        created_at=run.created_at,
        posted_at=run.posted_at,
        reversed_at=run.reversed_at,
        lines=[_run_line_response(ln) for ln in run.lines],
        travel_claims=[_linked_claim_response(c) for c in (travel_claims or [])],
    )


async def _settings_response(
    db: DbSession, company_context: CurrentCompany, row: PayrollSettings
) -> PayrollSettingsResponse:
    skattekort_avail = service.is_skattekort_available()
    sysuser = (
        await systemuser_service.approved_for_resource(
            db, company_context.company, systemregister.SKATTEKORT_RESOURCE
        )
        if skattekort_avail
        else None
    )
    return PayrollSettingsResponse(
        company_id=company_context.company.id,
        underenhet_orgnr=row.underenhet_orgnr,
        aga_zone=row.aga_zone,
        aga_beregningsregel=row.aga_beregningsregel,
        aga_rate=aga.aga_rate(
            row.aga_zone, year=utc_now().year, beregningsregel=row.aga_beregningsregel
        ),
        default_feriepenger_rate=row.default_feriepenger_rate,
        otp_rate=row.otp_rate,
        otp_provider_name=row.otp_provider_name,
        otp_provider_orgnr=row.otp_provider_orgnr,
        default_payday_day=row.default_payday_day,
        show_manual_tax_withholding=row.show_manual_tax_withholding,
        skatteetaten_payment_account=aga.SKATTEETATEN_PAYMENT_ACCOUNT,
        pii_configured=pii.is_pii_encryption_configured(),
        skattekort_available=skattekort_avail,
        systembruker_skattekort_klar=skattekort_avail and sysuser is not None,
        updated_at=row.updated_at,
    )


def _parse_extra_tax_override_field(
    item: BaseModel,
    field_name: str,
    *,
    error_message: str,
) -> Decimal | None:
    """Resolve an optional per-run extra-tax override field using ``model_fields_set``.

    - Field omitted -> ``None`` (inherit employee standing setting or draft default).
    - Field explicitly ``null`` or ``0`` -> ``Decimal("0.00")`` (disable extra tax for this run).
    - Field set to a numeric value -> parsed ``Decimal``.
    """
    if field_name not in item.model_fields_set:
        return None
    raw = getattr(item, field_name)
    if raw is None:
        return Decimal("0.00")
    return _parse_employment_decimal(raw, error_message=error_message)


def _parse_optional_target_tax(raw: Decimal | str | None) -> Decimal | None:
    """Parse an optional target total withholding tax in NOK (None/blank -> automatic)."""
    if raw is None:
        return None
    if isinstance(raw, str) and not raw.strip():
        return None
    return _parse_employment_decimal(raw, error_message=_TARGET_TAX_ERROR)


def _to_overrides(items: list[PayrollLineOverrideRequest]) -> list[service.LineOverrideInput]:
    return [
        service.LineOverrideInput(
            employee_id=item.employee_id,
            base_salary=(
                _parse_employment_decimal(item.base_salary, error_message=_AMOUNT_ERROR)
                if item.base_salary is not None
                else None
            ),
            bonus=_parse_employment_decimal(item.bonus, error_message=_AMOUNT_ERROR),
            other_taxable=_parse_employment_decimal(
                item.other_taxable, error_message=_AMOUNT_ERROR
            ),
            vacation_deduction=_parse_employment_decimal(
                item.vacation_deduction, error_message=_AMOUNT_ERROR
            ),
            holiday_pay_payout=(
                _parse_employment_decimal(item.holiday_pay_payout, error_message=_AMOUNT_ERROR)
                if item.holiday_pay_payout is not None
                else None
            ),
            extra_tax_amount=_parse_extra_tax_override_field(
                item, "extra_tax_amount", error_message=_EXTRA_TAX_AMOUNT_ERROR
            ),
            extra_tax_min_percent=_parse_extra_tax_override_field(
                item, "extra_tax_min_percent", error_message=_EXTRA_TAX_PERCENT_ERROR
            ),
            target_forskuddstrekk=_parse_optional_target_tax(item.target_forskuddstrekk),
        )
        for item in items
    ]


def _to_draft_override_patches(
    items: list[PayrollDraftLineOverrideRequest],
) -> list[service.DraftLineOverridePatch]:
    return [
        service.DraftLineOverridePatch(
            employee_id=item.employee_id,
            base_salary=(
                _parse_employment_decimal(item.base_salary, error_message=_AMOUNT_ERROR)
                if item.base_salary is not None
                else None
            ),
            bonus=(
                _parse_employment_decimal(item.bonus, error_message=_AMOUNT_ERROR)
                if item.bonus is not None
                else None
            ),
            other_taxable=(
                _parse_employment_decimal(item.other_taxable, error_message=_AMOUNT_ERROR)
                if item.other_taxable is not None
                else None
            ),
            vacation_deduction=(
                _parse_employment_decimal(item.vacation_deduction, error_message=_AMOUNT_ERROR)
                if item.vacation_deduction is not None
                else None
            ),
            holiday_pay_payout=(
                _parse_employment_decimal(item.holiday_pay_payout, error_message=_AMOUNT_ERROR)
                if item.holiday_pay_payout is not None
                else None
            ),
            extra_tax_amount=_parse_extra_tax_override_field(
                item, "extra_tax_amount", error_message=_EXTRA_TAX_AMOUNT_ERROR
            ),
            extra_tax_min_percent=_parse_extra_tax_override_field(
                item, "extra_tax_min_percent", error_message=_EXTRA_TAX_PERCENT_ERROR
            ),
            clear_extra_tax_amount_override=item.clear_extra_tax_amount_override,
            clear_extra_tax_min_percent_override=item.clear_extra_tax_min_percent_override,
            target_forskuddstrekk=_parse_optional_target_tax(item.target_forskuddstrekk),
            clear_target_forskuddstrekk_override=item.clear_target_forskuddstrekk_override,
        )
        for item in items
    ]


def _to_variable_lines(
    items: list[PayrollVariableLineRequest],
) -> list[service.VariableLineInput]:
    return [
        service.VariableLineInput(
            employee_id=item.employee_id,
            kind=item.kind,
            description=item.description,
            hours=item.hours,
            rate=item.rate,
            amount=item.amount,
            feriepenger_eligible=item.feriepenger_eligible,
            is_net_deduction=item.is_net_deduction,
            pay_code_id=item.pay_code_id,
            gl_account=item.gl_account,
            aga_liable=item.aga_liable,
            taxable=item.taxable,
            amelding_beskrivelse=item.amelding_beskrivelse,
        )
        for item in items
    ]


# --- Routes: settings -------------------------------------------------------------------


@router.get("/companies/{company_id}/lonn/innstillinger", openapi_extra=KEY_READ)
async def get_payroll_settings(context: CurrentCompany, db: DbSession) -> PayrollSettingsResponse:
    """Read the company's payroll settings (underenhet orgnr, AGA zone, feriepenger, OTP).

    Returns default Norwegian AS values (zone 1 at 14.1 %, 12.0 % feriepenger,
    2.0 % OTP, payday on the 25th) before settings have been saved explicitly,
    along with Skatteetaten's direct withholding-tax payment account
    (``76940524802`` under the 2026 reform) and whether Maskinporten systembruker
    is ready for electronic tax-card fetching. Needs ``ledger:read``; keys need
    ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    row = await service.get_settings_for_company(db, context.company)
    return await _settings_response(db, context, row)


@router.put(
    "/companies/{company_id}/lonn/innstillinger",
    openapi_extra=key_write("endre lønnsinnstillinger"),
)
async def update_payroll_settings(
    payload: UpdatePayrollSettingsRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> PayrollSettingsResponse:
    """Save the company's payroll settings.

    Configures ``underenhet_orgnr`` (9-digit virksomhetsnummer required by
    A-melding), ``aga_zone`` (``1``, ``1a``, ``2``, ``3``, ``4``, ``4a``, ``5``),
    ``aga_beregningsregel`` (``generelleNaeringer`` or ``landbruk``),
    ``default_feriepenger_rate`` (``0.1020``, ``0.1200``, ``0.1250``, ``0.1430``, or
    ``0.0000`` for no holiday pay, meant for someone the Holidays Act does not
    cover, such as an owner who is the company's only employee),
    ``otp_rate`` (0.00 to 0.25), optional OTP provider info, default payday
    (1-31), and optional ``show_manual_tax_withholding`` (UI toggle showing a
    direct per-run total withholding column; defaults to ``false``). Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    otp_rate = _parse_employment_decimal(payload.otp_rate, error_message=_OTP_RATE_ERROR)
    row = await service.upsert_settings(
        db,
        company=context.company,
        user_id=user.id,
        underenhet_orgnr=payload.underenhet_orgnr,
        aga_zone=payload.aga_zone,
        aga_beregningsregel=payload.aga_beregningsregel,
        default_feriepenger_rate=payload.default_feriepenger_rate,
        otp_rate=otp_rate,
        otp_provider_name=payload.otp_provider_name,
        otp_provider_orgnr=payload.otp_provider_orgnr,
        default_payday_day=payload.default_payday_day,
        show_manual_tax_withholding=payload.show_manual_tax_withholding,
    )
    return await _settings_response(db, context, row)


# --- Routes: employees & employments ----------------------------------------------------


@router.get("/companies/{company_id}/lonn/ansatte", openapi_extra=KEY_READ)
async def list_employees(
    context: CurrentCompany,
    db: DbSession,
    include_inactive: Annotated[bool, Query()] = False,
) -> list[EmployeeResponse]:
    """List the company's employees, their tax-card metadata, and employments.

    National IDs (fødselsnummer / D-nummer) are encrypted at rest and returned
    strictly masked (``fnr_masked``, e.g. ``150585 *****``). Pass
    ``include_inactive=true`` to include deactivated employees. Needs
    ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_employees(db, context.company, include_inactive=include_inactive)
    return [_employee_response(emp) for emp in rows]


@router.post(
    "/companies/{company_id}/lonn/ansatte",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("registrere en ansatt"),
)
async def create_employee(
    payload: CreateEmployeeRequest,
    context: CurrentCompany,
    db: DbSession,
) -> EmployeeResponse:
    """Register an employee on the company.

    Validates the 11-digit Norwegian fødselsnummer or D-nummer (mod-11, real and
    Tenor synthetic numbers accepted), encrypts it with Fernet, and stores a
    keyed HMAC-SHA256 digest for per-company deduplication. Optional standing
    voluntary extra tax withholding (``extra_tax_amount`` in NOK >= 0 and/or
    ``extra_tax_min_percent`` in (0, 100], skattebetalingsloven § 5-5 andre ledd)
    is stored separately from the official skattekort so Skatteetaten refreshes
    never overwrite it.

    Security rule 5: an API key may never set an employee's ``bank_account``
    (payee kontonummer). Omit ``bank_account`` when calling with an agent key;
    passing a bank account with an agent key refuses with 403
    ``not_for_agent_keys``. Refusals: 409 ``duplicate_employee``, 422
    ``invalid_payroll_data``, 503 ``payroll_pii_not_available`` when encryption
    is unconfigured. Needs ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if context.agent_key is not None and (payload.bank_account or "").strip():
        raise NotForAgentKeysError(
            "en API-nøkkel kan ikke sette bankkontonummer for ansatte. Personen må legge inn "
            "kontonummer selv i Myntos."
        )
    extra_tax_amount = (
        _parse_employment_decimal(payload.extra_tax_amount, error_message=_EXTRA_TAX_AMOUNT_ERROR)
        if payload.extra_tax_amount is not None
        else None
    )
    extra_tax_min_percent = (
        _parse_employment_decimal(
            payload.extra_tax_min_percent, error_message=_EXTRA_TAX_PERCENT_ERROR
        )
        if payload.extra_tax_min_percent is not None
        else None
    )
    emp = await service.create_employee(
        db,
        company=context.company,
        full_name=payload.full_name,
        fnr=payload.fnr,
        employee_number=payload.employee_number,
        email=payload.email,
        bank_account=payload.bank_account,
        birth_date=payload.birth_date,
        address_line=payload.address_line,
        postal_code=payload.postal_code,
        city=payload.city,
        country_code=payload.country_code,
        feriepenger_rate=payload.feriepenger_rate,
        extra_tax_amount=extra_tax_amount,
        extra_tax_min_percent=extra_tax_min_percent,
    )
    return _employee_response(emp)


@router.get("/companies/{company_id}/lonn/ansatte/{employee_id}", openapi_extra=KEY_READ)
async def get_employee(
    employee_id: int, context: CurrentCompany, db: DbSession
) -> EmployeeResponse:
    """Read one employee's details, masked fødselsnummer, tax card, and employments.

    Refusals: 404 ``employee_not_found`` when the id is not on this company.
    Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    emp = await service.get_employee(db, context.company, employee_id)
    return _employee_response(emp)


@router.patch(
    "/companies/{company_id}/lonn/ansatte/{employee_id}",
    openapi_extra=key_write("endre opplysninger om en ansatt"),
)
async def update_employee(
    employee_id: int,
    payload: UpdateEmployeeRequest,
    context: CurrentCompany,
    db: DbSession,
) -> EmployeeResponse:
    """Update employee details, feriepenger rate, voluntary extra tax, or active status.

    ``feriepenger_rate`` overrides the company default with the same values as
    the settings (``0.0000`` included, for no holiday pay);
    ``clear_feriepenger_rate`` returns the employee to the company default.

    Supports standing voluntary extra tax withholding (``extra_tax_amount`` in
    NOK >= 0 and/or ``extra_tax_min_percent`` in (0, 100], skattebetalingsloven
    § 5-5 andre ledd); pass ``null`` (or ``clear_extra_tax_amount`` /
    ``clear_extra_tax_min_percent``) to remove a standing extra withholding.
    Voluntary extra withholding is strictly one-way (can only increase tax above
    the official skattekort, never reduce it) and survives Skatteetaten
    skattekort refreshes.

    Security rule 5: an API key may never set or change ``bank_account``.
    Including ``bank_account`` in the payload when calling with an agent key
    refuses with 403 ``not_for_agent_keys``. Refusals: 404 ``employee_not_found``,
    422 ``invalid_payroll_data``. Needs ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    update_bank = "bank_account" in payload.model_fields_set
    if context.agent_key is not None and update_bank:
        raise NotForAgentKeysError(
            "en API-nøkkel kan ikke sette eller endre bankkontonummer for ansatte. Personen må "
            "gjøre dette selv i Myntos."
        )
    update_extra_amt = "extra_tax_amount" in payload.model_fields_set
    update_extra_pct = "extra_tax_min_percent" in payload.model_fields_set
    extra_tax_amount = (
        _parse_employment_decimal(payload.extra_tax_amount, error_message=_EXTRA_TAX_AMOUNT_ERROR)
        if payload.extra_tax_amount is not None
        else None
    )
    extra_tax_min_percent = (
        _parse_employment_decimal(
            payload.extra_tax_min_percent, error_message=_EXTRA_TAX_PERCENT_ERROR
        )
        if payload.extra_tax_min_percent is not None
        else None
    )
    emp = await service.update_employee(
        db,
        company=context.company,
        employee_id=employee_id,
        full_name=payload.full_name,
        employee_number=payload.employee_number,
        email=payload.email,
        bank_account=payload.bank_account,
        update_bank_account=update_bank,
        birth_date=payload.birth_date,
        address_line=payload.address_line,
        postal_code=payload.postal_code,
        city=payload.city,
        country_code=payload.country_code,
        feriepenger_rate=payload.feriepenger_rate,
        clear_feriepenger_rate=payload.clear_feriepenger_rate,
        extra_tax_amount=extra_tax_amount,
        update_extra_tax_amount=update_extra_amt,
        clear_extra_tax_amount=payload.clear_extra_tax_amount,
        extra_tax_min_percent=extra_tax_min_percent,
        update_extra_tax_min_percent=update_extra_pct,
        clear_extra_tax_min_percent=payload.clear_extra_tax_min_percent,
        is_active=payload.is_active,
    )
    return _employee_response(emp)


@router.put(
    "/companies/{company_id}/lonn/ansatte/{employee_id}/skattekort",
    openapi_extra=key_write("registrere eller endre skattekort for en ansatt"),
)
async def set_manual_skattekort(
    employee_id: int,
    payload: ManualSkattekortRequest,
    context: CurrentCompany,
    db: DbSession,
) -> EmployeeResponse:
    """Manually set or update an employee's tax card (fallback when not fetched electronically).

    Supports ``tabellkort`` (2026 tables 8000-9150, optional secondary ``prosent``),
    ``prosentkort``, ``frikort`` (with ``frikort_belop`` and ``frikort_brukt``),
    ``kildeskatt`` (flat rate, no half-tax, no tax-free June holiday pay), or
    ``mangler`` (triggers statutory 50 % deduction). Needs ``ledger:write``;
    keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    emp = await service.set_manual_skattekort(
        db,
        company=context.company,
        employee_id=employee_id,
        skattekort_type=payload.skattekort_type,
        year=payload.year,
        tabellnummer=payload.tabellnummer,
        prosent=payload.prosent,
        frikort_belop=payload.frikort_belop,
        frikort_brukt=payload.frikort_brukt,
    )
    return _employee_response(emp)


@router.post(
    "/companies/{company_id}/lonn/ansatte/{employee_id}/arbeidsforhold",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette et arbeidsforhold"),
)
async def create_employment(
    employee_id: int,
    payload: CreateEmploymentRequest,
    context: CurrentCompany,
    db: DbSession,
) -> EmploymentResponse:
    """Create an employment contract (arbeidsforhold) for an employee.

    Required for A-melding reporting and automatic fixed monthly salary
    calculation. ``occupation_code`` must be a 7-digit STYRK-08 code (default
    ``1120105`` for daglig leder). ``arbeidsforhold_id`` is generated
    automatically if omitted. Needs ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    start_date = _parse_employment_date(payload.start_date, error_message=_START_DATE_ERROR)
    end_date = (
        _parse_employment_date(payload.end_date, error_message=_END_DATE_ERROR)
        if payload.end_date is not None
        else None
    )
    monthly_salary = _parse_employment_decimal(
        payload.monthly_salary, error_message=_MONTHLY_SALARY_ERROR
    )
    fte_percent = _parse_employment_decimal(payload.fte_percent, error_message=_FTE_PERCENT_ERROR)
    hours_per_week = _parse_employment_decimal(
        payload.hours_per_week, error_message=_HOURS_PER_WEEK_ERROR
    )
    row = await service.create_employment(
        db,
        company=context.company,
        employee_id=employee_id,
        start_date=start_date,
        monthly_salary=monthly_salary,
        arbeidsforhold_id=payload.arbeidsforhold_id,
        employment_type=payload.employment_type,
        end_date=end_date,
        end_reason=payload.end_reason,
        occupation_code=payload.occupation_code,
        fte_percent=fte_percent,
        hours_per_week=hours_per_week,
        salary_type=payload.salary_type,
        remuneration_type=payload.remuneration_type,
        working_time_scheme=payload.working_time_scheme,
        is_primary=payload.is_primary,
    )
    return _employment_response(row)


@router.patch(
    "/companies/{company_id}/lonn/arbeidsforhold/{employment_id}",
    openapi_extra=key_write("endre et arbeidsforhold"),
)
async def update_employment(
    employment_id: int,
    payload: UpdateEmploymentRequest,
    context: CurrentCompany,
    db: DbSession,
) -> EmploymentResponse:
    """Update an existing employment (start date, salary, FTE %, occupation code, or end date).

    Refusals: 404 ``employment_not_found``, 422 ``invalid_payroll_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    start_date = (
        _parse_employment_date(payload.start_date, error_message=_START_DATE_ERROR)
        if payload.start_date is not None
        else None
    )
    monthly_salary = (
        _parse_employment_decimal(payload.monthly_salary, error_message=_MONTHLY_SALARY_ERROR)
        if payload.monthly_salary is not None
        else None
    )
    fte_percent = (
        _parse_employment_decimal(payload.fte_percent, error_message=_FTE_PERCENT_ERROR)
        if payload.fte_percent is not None
        else None
    )
    hours_per_week = (
        _parse_employment_decimal(payload.hours_per_week, error_message=_HOURS_PER_WEEK_ERROR)
        if payload.hours_per_week is not None
        else None
    )
    end_date = (
        _parse_employment_date(payload.end_date, error_message=_END_DATE_ERROR)
        if payload.end_date is not None
        else None
    )
    row = await service.update_employment(
        db,
        company=context.company,
        employment_id=employment_id,
        start_date=start_date,
        monthly_salary=monthly_salary,
        fte_percent=fte_percent,
        hours_per_week=hours_per_week,
        occupation_code=payload.occupation_code,
        end_date=end_date,
        clear_end_date=payload.clear_end_date,
        end_reason=payload.end_reason,
        is_primary=payload.is_primary,
    )
    return _employment_response(row)


@router.post(
    "/companies/{company_id}/lonn/skattekort/hent",
    openapi_extra=key_send("hente skattekort fra Skatteetaten"),
)
async def fetch_skattekort(
    payload: FetchSkattekortRequest,
    context: CurrentCompany,
    db: DbSession,
) -> FetchSkattekortResponse:
    """Fetch electronic tax cards from Skatteetaten via Maskinporten systembruker.

    Orders and downloads tax cards for active employees (or the subset in
    ``employee_ids``) from Skatteetaten's ``skattekorttilarbeidsgiver`` API
    using the company's approved Altinn 3 systembruker covering
    ``ske-skattekort-til-arbeidsgiver``. Contacts an external government API, so
    agent-key calls always pause for human approval on ``/godkjenning/``.
    Refusals: 503 ``skattekort_not_available`` when unconfigured or systembruker
    is missing; 502 ``skattekort_remote`` on upstream errors. Needs
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    employees, updated = await service.fetch_skattekort_from_skatteetaten(
        db,
        company=context.company,
        year=payload.year,
        employee_ids=payload.employee_ids,
    )
    return FetchSkattekortResponse(
        year=payload.year,
        updated_count=updated,
        employees=[_employee_response(emp) for emp in employees],
    )


# --- Routes: payroll runs, ready travel claims, payslips & NAV refunds ------------------


@router.get("/companies/{company_id}/lonn/reiseregninger-klare", openapi_extra=KEY_READ)
async def list_ready_travel_claims(
    context: CurrentCompany,
    db: DbSession,
) -> list[ReadyTravelClaimResponse]:
    """List approved or booked unpaid AS travel claims ready to include in a payroll run.

    Excludes drafts, ENK kjørebok entries, claims already paid out directly via
    ``/reise/{id}/utbetal``, and claims already linked to a non-reversed payroll
    run. Includes ``matched_employee_id`` (from explicit ``employee_id`` or unique
    full-name match), total km, and taxable km/diett excess. Needs
    ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await service.list_ready_travel_claims(db, context.company)
    return [
        ReadyTravelClaimResponse(
            id=it.id,
            claim_number=it.claim_number,
            claim_type=it.claim_type,
            status=it.status,
            employee_id=it.employee_id,
            matched_employee_id=it.matched_employee_id,
            matched_employee_name=it.matched_employee_name,
            claimant_name=it.claimant_name,
            title=it.title,
            total_amount=it.total_amount,
            tax_free_amount=it.tax_free_amount,
            taxable_amount=it.taxable_amount,
            km_total=it.km_total,
            taxable_km_excess=it.taxable_km_excess,
            taxable_diett_excess=it.taxable_diett_excess,
            is_booked=it.is_booked,
        )
        for it in items
    ]


@router.get("/companies/{company_id}/lonn/kjoringer", openapi_extra=KEY_READ)
async def list_payroll_runs(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int | None, Query(ge=2020, le=2100)] = None,
) -> list[PayrollRunResponse]:
    """List the company's payroll runs (draft, posted, and reversed), newest first.

    Optionally filter by ``year``. Each run includes per-employee line totals,
    hourly/variable wage lines, linked travel claims, statutory forskuddstrekk
    next-business-day due date, bimonthly AGA due date, and Skatteetaten's
    payment account (``76940524802``). Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_payroll_runs(db, context.company, year=year)
    claims_map = await service.travel_claims_by_run(db, context.company, [r.id for r in rows])
    return [_run_response(r, travel_claims=claims_map.get(r.id, [])) for r in rows]


@router.post(
    "/companies/{company_id}/lonn/kjoringer/forhandsvis",
    openapi_extra=KEY_PREVIEW,
)
async def preview_payroll_run(
    payload: PayrollRunInputRequest,
    context: CurrentCompany,
    db: DbSession,
) -> PayrollPreviewResponse:
    """Compute a complete payroll run and balanced NS 4102 voucher without saving.

    Calculates 2026 forskuddstrekk (tabellkort/prosentkort/frikort/kildeskatt/50 %
    fallback, with optional ``halv_skatt`` in November/December and voluntary
    extra withholding per skattebetalingsloven § 5-5 andre ledd via standing
    employee settings or per-run ``overrides.extra_tax_amount`` /
    ``overrides.extra_tax_min_percent`` / ``overrides.target_forskuddstrekk``), 2026 zone-based
    AGA (including zone 1a 850 000 kr fribeløp tracking), feriepenger accrual
    (including 60+ 6G cap), OTP pension, hourly/variable lines (``variable_lines``),
    approved AS travel claims (``travel_claim_ids``), optional June holiday-pay
    settlement (``is_june_settlement=true``), and the exact debit/credit lines
    that would hit journal ``LONN``. Stores nothing. Needs ``ledger:write``;
    agent keys run this immediately with ``write`` scope (preview).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    payday = (
        _parse_employment_date(payload.payday, error_message=_PAYDAY_DATE_ERROR)
        if payload.payday is not None
        else None
    )
    prev = await service.preview_payroll_run(
        db,
        company=context.company,
        year=payload.year,
        month=payload.month,
        payday=payday,
        is_june_settlement=payload.is_june_settlement,
        halv_skatt=payload.halv_skatt,
        overrides=_to_overrides(payload.overrides),
        variable_lines=_to_variable_lines(payload.variable_lines),
        travel_claim_ids=payload.travel_claim_ids,
    )
    return PayrollPreviewResponse(
        year=prev.year,
        month=prev.month,
        period=prev.period,
        payday=prev.payday,
        is_june_settlement=prev.is_june_settlement,
        halv_skatt=prev.halv_skatt,
        aga_zone=prev.aga_zone,
        aga_beregningsregel=prev.aga_beregningsregel,
        aga_rate=prev.aga_rate,
        otp_rate=prev.otp_rate,
        forskuddstrekk_due_date=prev.forskuddstrekk_due_date,
        aga_due_date=prev.aga_due_date,
        skatteetaten_payment_account=aga.SKATTEETATEN_PAYMENT_ACCOUNT,
        total_gross=prev.total_gross,
        total_holiday_pay_payout=prev.total_holiday_pay_payout,
        total_vacation_deduction=prev.total_vacation_deduction,
        total_forskuddstrekk=prev.total_forskuddstrekk,
        total_net=prev.total_net,
        total_aga=prev.total_aga,
        total_feriepenger_accrued=prev.total_feriepenger_accrued,
        total_aga_feriepenger_accrued=prev.total_aga_feriepenger_accrued,
        total_otp=prev.total_otp,
        total_travel_tax_free=prev.total_travel_tax_free,
        total_travel_taxable=prev.total_travel_taxable,
        total_net_deduction=prev.total_net_deduction,
        total_taxable_benefits=prev.total_taxable_benefits,
        total_garnishment_deduction=prev.total_garnishment_deduction,
        lines=[
            PayrollPreviewLineResponse(
                employee_id=ln.employee_id,
                employment_id=ln.employment_id,
                employee_name=ln.employee_name,
                fnr_masked=ln.fnr_masked,
                skattekort_type=ln.skattekort_type,
                skattekort_tabell=ln.skattekort_tabell,
                skattekort_prosent=ln.skattekort_prosent,
                base_salary=ln.base_salary,
                bonus=ln.bonus,
                other_taxable=ln.other_taxable,
                vacation_deduction=ln.vacation_deduction,
                holiday_pay_payout=ln.holiday_pay_payout,
                travel_tax_free=ln.travel_tax_free,
                travel_taxable=ln.travel_taxable,
                net_deduction=ln.net_deduction,
                taxable_benefits=ln.taxable_benefits,
                garnishment_deduction=ln.garnishment_deduction,
                gross_salary=ln.gross_salary,
                forskuddstrekk=ln.forskuddstrekk,
                extra_forskuddstrekk=ln.extra_forskuddstrekk,
                extra_tax_override_amount=ln.extra_tax_override_amount,
                extra_tax_override_min_percent=ln.extra_tax_override_min_percent,
                target_forskuddstrekk_override=ln.target_forskuddstrekk_override,
                net_pay=ln.net_pay,
                feriepenger_basis=ln.feriepenger_basis,
                feriepenger_rate=ln.feriepenger_rate,
                feriepenger_accrued=ln.feriepenger_accrued,
                aga_basis=ln.aga_basis,
                aga_amount=ln.aga_amount,
                aga_feriepenger_accrued=ln.aga_feriepenger_accrued,
                otp_basis=ln.otp_basis,
                otp_amount=ln.otp_amount,
                variable_lines=[
                    PayrollVariableLineResponse(
                        id=None,
                        employee_id=vl.employee_id,
                        kind=vl.kind,
                        description=vl.description,
                        hours=vl.hours,
                        rate=vl.rate,
                        amount=vl.amount,
                        feriepenger_eligible=vl.feriepenger_eligible,
                        is_net_deduction=vl.is_net_deduction,
                        pay_code_id=vl.pay_code_id,
                        gl_account=vl.gl_account,
                        aga_liable=vl.aga_liable,
                        taxable=vl.taxable,
                        amelding_beskrivelse=vl.amelding_beskrivelse,
                    )
                    for vl in ln.variable_lines
                ],
                benefit_lines=[
                    PayrollRunBenefitLineResponse(
                        id=None,
                        benefit_id=bl.benefit_id,
                        benefit_kind=bl.benefit_kind,
                        description=bl.description,
                        gl_account=bl.gl_account,
                        taxable_value=bl.taxable_value,
                    )
                    for bl in ln.benefit_lines
                ],
                deduction_lines=[
                    PayrollRunDeductionLineResponse(
                        id=None,
                        deduction_id=dl.deduction_id,
                        deduction_kind=dl.deduction_kind,
                        creditor_name=dl.creditor_name,
                        gl_account=dl.gl_account,
                        amount=dl.amount,
                    )
                    for dl in ln.deduction_lines
                ],
            )
            for ln in prev.lines
        ],
        voucher_lines=[
            PlannedVoucherLineResponse(
                account_number=vl.account_number,
                description=vl.description,
                debit=vl.debit,
                credit=vl.credit,
            )
            for vl in prev.voucher_lines
        ],
        travel_claims=[_linked_claim_response(c) for c in prev.travel_claims],
        warnings=prev.warnings,
    )


@router.post(
    "/companies/{company_id}/lonn/kjoringer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette utkast til lønnskjøring"),
)
async def create_payroll_run(
    payload: PayrollRunInputRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> PayrollRunResponse:
    """Create a draft (``utkast``) payroll run without touching the general ledger.

    Persists optional hourly/variable wage lines (``variable_lines``) and links
    any selected approved AS travel claims (``travel_claim_ids``) so they cannot
    be paid twice. Review the draft figures and then call ``POST …/bokfor`` to
    post the immutable ``LONN`` voucher and archive employee payslip PDFs. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    payday = (
        _parse_employment_date(payload.payday, error_message=_PAYDAY_DATE_ERROR)
        if payload.payday is not None
        else None
    )
    run = await service.create_payroll_run_draft(
        db,
        company=context.company,
        user_id=user.id,
        year=payload.year,
        month=payload.month,
        payday=payday,
        is_june_settlement=payload.is_june_settlement,
        halv_skatt=payload.halv_skatt,
        overrides=_to_overrides(payload.overrides),
        variable_lines=_to_variable_lines(payload.variable_lines),
        travel_claim_ids=payload.travel_claim_ids,
    )
    claims_map = await service.travel_claims_by_run(db, context.company, [run.id])
    return _run_response(run, travel_claims=claims_map.get(run.id, []))


@router.get("/companies/{company_id}/lonn/kjoringer/{payroll_run_id}", openapi_extra=KEY_READ)
async def get_payroll_run(
    payroll_run_id: int, context: CurrentCompany, db: DbSession
) -> PayrollRunResponse:
    """Read one payroll run, its per-employee lines, variable lines, and linked travel claims.

    Refusals: 404 ``payroll_run_not_found``. Needs ``ledger:read``; keys need
    ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    run = await service.get_payroll_run(db, context.company, payroll_run_id)
    claims_map = await service.travel_claims_by_run(db, context.company, [run.id])
    return _run_response(run, travel_claims=claims_map.get(run.id, []))


@router.patch(
    "/companies/{company_id}/lonn/kjoringer/{payroll_run_id}",
    openapi_extra=key_write("endre utkast til lønnskjøring"),
)
async def update_payroll_run(
    payroll_run_id: int,
    payload: UpdatePayrollRunDraftRequest,
    context: CurrentCompany,
    db: DbSession,
) -> PayrollRunResponse:
    """Update an unposted ``utkast`` payroll run and recalculate tax, AGA, holiday pay, and OTP.

    Allows adjusting ``payday``, ``is_june_settlement``, ``halv_skatt``,
    per-employee ``overrides`` (``base_salary``, ``bonus``, ``other_taxable``,
    ``vacation_deduction``, ``holiday_pay_payout``, ``extra_tax_amount``,
    ``extra_tax_min_percent``, ``target_forskuddstrekk``), ``variable_lines``, and
    ``travel_claim_ids`` before posting. Omitted fields preserve the draft's
    existing values while recomputing all totals against the company's current
    payroll settings (such as OTP rate or AGA zone) and employee tax cards.
    Posted and reversed payroll runs are immutable and refuse edits with 409
    ``payroll_run_state`` (use ``POST …/reverser`` instead). Refusals: 404
    ``payroll_run_not_found`` / ``employee_not_found``; 409 ``payroll_run_state`` /
    ``payroll_run_conflict``; 422 ``invalid_payroll_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    payday = (
        _parse_employment_date(payload.payday, error_message=_PAYDAY_DATE_ERROR)
        if payload.payday is not None
        else None
    )
    overrides = (
        _to_draft_override_patches(payload.overrides) if payload.overrides is not None else None
    )
    variable_lines = (
        _to_variable_lines(payload.variable_lines) if payload.variable_lines is not None else None
    )
    run = await service.update_payroll_run_draft(
        db,
        company=context.company,
        payroll_run_id=payroll_run_id,
        payday=payday,
        is_june_settlement=payload.is_june_settlement,
        halv_skatt=payload.halv_skatt,
        overrides=overrides,
        variable_lines=variable_lines,
        travel_claim_ids=payload.travel_claim_ids,
    )
    claims_map = await service.travel_claims_by_run(db, context.company, [run.id])
    return _run_response(run, travel_claims=claims_map.get(run.id, []))


@router.delete(
    "/companies/{company_id}/lonn/kjoringer/{payroll_run_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette utkast til lønnskjøring"),
)
async def delete_payroll_run(
    payroll_run_id: int, context: CurrentCompany, db: DbSession
) -> Response:
    """Delete an unposted ``utkast`` payroll run and unlink any attached travel claims.

    Posted and reversed payroll runs are immutable and refuse deletion with 409
    ``payroll_run_state``; use ``POST …/reverser`` instead. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_payroll_run_draft(
        db, company=context.company, payroll_run_id=payroll_run_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/companies/{company_id}/lonn/kjoringer/{payroll_run_id}/bokfor",
    openapi_extra=key_post("bokføre en lønnskjøring"),
)
async def post_payroll_run(
    payroll_run_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> PayrollRunResponse:
    """Post a draft payroll run to journal ``LONN`` and archive employee payslip PDFs.

    Posts one balanced NS 4102 voucher dated on ``payday`` across accounts
    ``5000``, ``5020``, ``5400``, ``5401``, ``5940``, ``2600``, ``2770``,
    ``2780``, ``2930``, ``2940``, ``2950``, plus ``2910`` or travel expense
    accounts (``7100/7140/7150/7160`` + ``2710``) when travel claims are
    included (never ``1950``). Checks financial-year openness and monthly period
    locks on ``payday``. Marks linked travel claims as ``utbetalt``. Once posted,
    the run is immutable and can only be undone via ``POST …/reverser``. Needs
    ``ledger:write``; keys need ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    run = await service.post_payroll_run(
        db,
        storage,
        company=context.company,
        payroll_run_id=payroll_run_id,
        user_id=user.id,
    )
    claims_map = await service.travel_claims_by_run(db, context.company, [run.id])
    return _run_response(run, travel_claims=claims_map.get(run.id, []))


@router.post(
    "/companies/{company_id}/lonn/kjoringer/{payroll_run_id}/reverser",
    openapi_extra=key_post("reversere en bokført lønnskjøring"),
)
async def reverse_payroll_run(
    payroll_run_id: int,
    payload: ReversePayrollRunRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> PayrollRunResponse:
    """Reverse a posted payroll run with a counter-voucher and written reason.

    Uses ``posting.build_reversal`` in journal ``LONN`` on the original posting
    date, checks period locks, records ``reason`` in ``VoucherExplanation``, and
    unlinks any attached travel claims so they can be included in a corrected
    run. Never edits or deletes the original voucher. Refusals: 409
    ``payroll_run_state``, ``period_locked``, ``closed_financial_year``; 422
    ``invalid_payroll_data`` if ``reason`` is too short. Needs ``ledger:write``;
    keys need ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    run = await service.reverse_payroll_run(
        db,
        company=context.company,
        payroll_run_id=payroll_run_id,
        reason=payload.reason,
        user_id=user.id,
    )
    claims_map = await service.travel_claims_by_run(db, context.company, [run.id])
    return _run_response(run, travel_claims=claims_map.get(run.id, []))


@router.get(
    "/companies/{company_id}/lonn/kjoringer/{payroll_run_id}/lonnsslipp/{payroll_line_id}/pdf",
    openapi_extra=KEY_READ,
)
async def download_payslip_pdf(
    payroll_run_id: int,
    payroll_line_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> Response:
    """Download one employee's payslip PDF (lønnsslipp) for a posted payroll run.

    Meets arbeidsmiljøloven § 14-15 (5) (employer, employee, period, payday,
    itemized earnings/variable lines/travel reimbursements/deductions,
    feriepengegrunnlag, and YTD summary). Per Norwegian GDPR rules, the PDF
    NEVER contains the employee's fødselsnummer and is NEVER password-protected
    with fødselsnummer. Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    pdf_bytes, filename = await service.get_payslip_pdf(
        db,
        storage,
        company=context.company,
        payroll_run_id=payroll_run_id,
        payroll_line_id=payroll_line_id,
    )
    return file_response(
        pdf_bytes,
        media_type=PDF_CONTENT_TYPE,
        filename=filename,
        fallback="lonnsslipp.pdf",
        extra_headers={"Cache-Control": "private, no-store"},
    )


# --- Routes: NAV sykepenger / foreldrepenger / pleiepenger refunds ----------------------


@router.get("/companies/{company_id}/lonn/nav-refusjon", openapi_extra=KEY_READ)
async def list_nav_refunds(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int | None, Query(ge=2020, le=2100)] = None,
) -> NavRefundListResponse:
    """List NAV refund claims (sykepenger, foreldrepenger, pleiepenger) with summary totals.

    Optionally filter by ``year`` (based on ``booked_date``). Returns
    ``outstanding_receivable`` (1579 balance on booked unpaid claims),
    ``received_ytd`` (paid claims), ``total_aga_reduction`` (2770/5400 AGA
    reductions on non-reversed claims), and all claims. Needs ``ledger:read``;
    keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    claims, summary = await nav_refund.list_nav_refunds(db, context.company, year=year)
    return NavRefundListResponse(
        outstanding_receivable=summary.outstanding_receivable,
        received_ytd=summary.received_ytd,
        total_aga_reduction=summary.total_aga_reduction,
        claims=[_nav_refund_response(c) for c in claims],
    )


@router.post(
    "/companies/{company_id}/lonn/nav-refusjon",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("registrere og bokføre krav om NAV-refusjon"),
)
async def create_nav_refund(
    payload: CreateNavRefundRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> NavRefundClaimResponse:
    """Register and book a NAV refund claim in journal ``LONN``.

    Posts ``Dr 1579 Krav på refusjon fra NAV`` / ``Cr 5800`` (sykepenger) or
    ``Cr 5820`` (foreldrepenger / pleiepenger) for ``refund_amount +
    feriepenger_refund_amount``, plus ``Dr 2770`` / ``Cr 5400`` for the employer
    AGA reduction (computed automatically from the company's AGA zone when
    ``aga_refund_amount`` is omitted). Enforces open financial year and period
    locks on ``booked_date`` (defaults to ``period_to``). Refusals: 404
    ``employee_not_found``; 409 ``period_locked``, ``closed_financial_year``;
    422 ``invalid_payroll_data``, ``invalid_amount``. Needs ``ledger:write``;
    keys need ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await nav_refund.create_nav_refund(
        db,
        company=context.company,
        employee_id=payload.employee_id,
        kind=payload.kind,
        period_from=payload.period_from,
        period_to=payload.period_to,
        refund_amount=payload.refund_amount,
        feriepenger_refund_amount=payload.feriepenger_refund_amount,
        aga_rate=payload.aga_rate,
        aga_refund_amount=payload.aga_refund_amount,
        booked_date=payload.booked_date,
        reference=payload.reference,
        note=payload.note,
        user_id=user.id,
    )
    return _nav_refund_response(row)


@router.post(
    "/companies/{company_id}/lonn/nav-refusjon/{claim_id}/utbetalt",
    openapi_extra=key_post("bokføre mottatt NAV-refusjon"),
)
async def mark_nav_refund_paid(
    claim_id: int,
    payload: MarkNavRefundPaidRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> NavRefundClaimResponse:
    """Book a received NAV payout: ``Dr 1920`` (or chosen bank account) / ``Cr 1579``.

    Enforces open financial year and period locks on ``paid_date``. Refusals:
    404 ``nav_refund_not_found``; 409 ``nav_refund_state``, ``period_locked``,
    ``closed_financial_year``; 422 ``invalid_payroll_data``. Needs
    ``ledger:write``; keys need ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await nav_refund.mark_nav_refund_paid(
        db,
        company=context.company,
        claim_id=claim_id,
        paid_date=payload.paid_date,
        payment_account_code=payload.payment_account_code,
        user_id=user.id,
    )
    return _nav_refund_response(row)


@router.post(
    "/companies/{company_id}/lonn/nav-refusjon/{claim_id}/reverser",
    openapi_extra=key_post("reversere NAV-refusjon"),
)
async def reverse_nav_refund(
    claim_id: int,
    payload: ReverseNavRefundRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> NavRefundClaimResponse:
    """Reverse a booked or paid NAV refund claim with counter-vouchers and a written reason.

    Reverses both the payout voucher (if paid) and the accrual/AGA voucher via
    ``posting.build_reversal`` in journal ``LONN``, enforcing period locks on
    every affected posting date and storing ``reason`` in ``VoucherExplanation``.
    Refusals: 404 ``nav_refund_not_found``; 409 ``nav_refund_state``,
    ``period_locked``, ``closed_financial_year``; 422 ``invalid_payroll_data``.
    Needs ``ledger:write``; keys need ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await nav_refund.reverse_nav_refund(
        db,
        company=context.company,
        claim_id=claim_id,
        reason=payload.reason,
        user_id=user.id,
    )
    return _nav_refund_response(row)


# --- Routes: employee user link, naturalytelser, utleggstrekk, custom pay codes ---------


@router.put(
    "/companies/{company_id}/lonn/ansatte/{employee_id}/bruker",
    summary="Link an employee to a company member user account (human-only)",
)
async def link_employee_user(
    employee_id: int,
    payload: LinkEmployeeUserRequest,
    context: CurrentCompany,
    db: DbSession,
) -> EmployeeResponse:
    """Link (or unlink) a company member user to an employee for Ansattportal (``/min-lonn/``).

    When ``user_id`` is set, the linked user can sign in and access their own
    profile, posted payslips, and annual Sammenstillingsoppgave PDFs via
    ``/companies/{company_id}/min-lonn/...`` without needing payroll admin
    rights. Pass ``{"user_id": null}`` to unlink. The target user must already
    hold a membership on this company and cannot be linked to two employees in
    the same company. Closed to API keys (access management is human-only,
    rule 5). Refusals: 404 ``employee_not_found``; 409 ``payroll_run_conflict``;
    422 ``invalid_payroll_data``. Needs ``member:manage``.
    """
    require_permission(context.membership.role, Permission.MEMBER_MANAGE)
    emp = await service.link_employee_user(
        db,
        company=context.company,
        employee_id=employee_id,
        user_id=payload.user_id,
    )
    return _employee_response(emp)


@router.get(
    "/companies/{company_id}/lonn/naturalytelser",
    summary="List recurring taxable employee benefits (naturalytelser)",
    openapi_extra=KEY_READ,
)
async def list_employee_benefits(
    context: CurrentCompany,
    db: DbSession,
    employee_id: Annotated[int | None, Query()] = None,
    active_only: Annotated[bool, Query()] = False,
) -> list[EmployeeBenefitResponse]:
    """List recurring taxable non-cash benefits (EKOM, firmabil, forsikring, fri bolig, annet).

    Active benefits overlapping a payroll period automatically increase the
    employee's withholding-tax basis and employer AGA basis without increasing
    net cash payout, and post a self-balancing ``Dr 52xx / Cr 5290`` pair on
    the ``LONN`` voucher per NS 4102. Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_employee_benefits(
        db, context.company, employee_id=employee_id, active_only=active_only
    )
    return [_benefit_response(r) for r in rows]


@router.post(
    "/companies/{company_id}/lonn/naturalytelser",
    status_code=status.HTTP_201_CREATED,
    summary="Register a recurring taxable benefit (naturalytelse)",
    openapi_extra=key_write("registrere naturalytelse for en ansatt"),
)
async def create_employee_benefit(
    payload: CreateEmployeeBenefitRequest,
    context: CurrentCompany,
    db: DbSession,
) -> EmployeeBenefitResponse:
    """Register a taxable non-cash benefit (naturalytelse) on an employee.

    Supports Norwegian statutory defaults when ``monthly_taxable_value`` is
    omitted: ``ekom`` defaults to ``366.00`` kr/month (4 392 kr/year statutory
    cap, FSFIN § 5-12-20); ``firmabil`` computes 30 % of ``car_list_price`` up
    to 370 300 kr (2026; 362 300 kr in 2025) + 20 % above, divided by 12 (with
    75 % list-price basis when ``year - car_first_reg_year > 3`` per FSFIN
    § 5-13-5, recalculated automatically for each payroll run's income year).
    Refusals: 404 ``employee_not_found``; 422 ``invalid_payroll_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.create_employee_benefit(
        db,
        company=context.company,
        employee_id=payload.employee_id,
        benefit_kind=payload.benefit_kind,
        description=payload.description,
        monthly_taxable_value=payload.monthly_taxable_value,
        car_list_price=payload.car_list_price,
        car_first_reg_year=payload.car_first_reg_year,
        active=payload.active,
        start_date=payload.start_date,
        end_date=payload.end_date,
    )
    return _benefit_response(row)


@router.patch(
    "/companies/{company_id}/lonn/naturalytelser/{benefit_id}",
    summary="Update a recurring taxable benefit (naturalytelse)",
    openapi_extra=key_write("oppdatere naturalytelse for en ansatt"),
)
async def update_employee_benefit(
    benefit_id: int,
    payload: UpdateEmployeeBenefitRequest,
    context: CurrentCompany,
    db: DbSession,
) -> EmployeeBenefitResponse:
    """Update description, taxable value, car details, dates, or active status of a benefit.

    Pass ``recalculate_value=true`` to recompute EKOM or firmabil statutory
    monthly taxable value from the current car list price and registration year
    (against ``year`` if given, or the current income year). Refusals: 404
    ``employee_benefit_not_found``; 422 ``invalid_payroll_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.update_employee_benefit(
        db,
        company=context.company,
        benefit_id=benefit_id,
        description=payload.description,
        monthly_taxable_value=payload.monthly_taxable_value,
        car_list_price=payload.car_list_price,
        car_first_reg_year=payload.car_first_reg_year,
        recalculate_value=payload.recalculate_value,
        year=payload.year,
        active=payload.active,
        start_date=payload.start_date,
        end_date=payload.end_date,
        clear_end_date=payload.clear_end_date,
    )
    return _benefit_response(row, year=payload.year)


@router.delete(
    "/companies/{company_id}/lonn/naturalytelser/{benefit_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a recurring taxable benefit (naturalytelse)",
    openapi_extra=key_write("slette naturalytelse for en ansatt"),
)
async def delete_employee_benefit(
    benefit_id: int, context: CurrentCompany, db: DbSession
) -> Response:
    """Delete a recurring benefit definition (already-posted payroll snapshots remain intact).

    Refusals: 404 ``employee_benefit_not_found``. Needs ``ledger:write``; keys
    need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_employee_benefit(db, company=context.company, benefit_id=benefit_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/companies/{company_id}/lonn/trekk",
    summary="List recurring post-tax deductions (utleggstrekk, bidragstrekk, fagforening)",
    openapi_extra=KEY_READ,
)
async def list_employee_deductions(
    context: CurrentCompany,
    db: DbSession,
    employee_id: Annotated[int | None, Query()] = None,
    active_only: Annotated[bool, Query()] = False,
) -> list[EmployeeDeductionResponse]:
    """List recurring post-tax employee deductions (utleggstrekk, bidragstrekk, fagforening).

    Active deductions overlapping a payroll period reduce net salary payout,
    credit liability accounts ``2620`` (utleggstrekk / bidragstrekk) or ``2690``
    (fagforening / annet trekk), automatically cap at ``total_debt_amount -
    deducted_so_far`` when a debt ceiling is set, and update ``deducted_so_far``
    atomically on posting and reversal. Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_employee_deductions(
        db, context.company, employee_id=employee_id, active_only=active_only
    )
    return [_deduction_response(r) for r in rows]


@router.post(
    "/companies/{company_id}/lonn/trekk",
    status_code=status.HTTP_201_CREATED,
    summary="Register a recurring garnishment or union deduction",
    openapi_extra=key_write("registrere trekk i lønn for en ansatt"),
)
async def create_employee_deduction(
    payload: CreateEmployeeDeductionRequest,
    context: CurrentCompany,
    db: DbSession,
) -> EmployeeDeductionResponse:
    """Register a recurring post-tax deduction (utleggstrekk, bidragstrekk, fagforening).

    Supply either a fixed ``monthly_amount`` or ``percent_of_gross`` (not both),
    plus optional ``total_debt_amount`` so Myntos automatically caps the final
    instalment and closes the garnishment once fully settled. Security rule 5:
    an API key may never set ``creditor_account`` (payee kontonummer); omit it
    when calling with an agent key or receive 403 ``not_for_agent_keys``.
    Refusals: 404 ``employee_not_found``; 422 ``invalid_payroll_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if context.agent_key is not None and (
        (payload.creditor_account or "").strip() or (payload.kid or "").strip()
    ):
        raise NotForAgentKeysError(
            "en API-nøkkel kan ikke sette bankkontonummer eller KID for trekkreditor. "
            "Personen må legge inn betalingsdetaljer selv i Myntos."
        )
    row = await service.create_employee_deduction(
        db,
        company=context.company,
        employee_id=payload.employee_id,
        deduction_kind=payload.deduction_kind,
        creditor_name=payload.creditor_name,
        creditor_account=payload.creditor_account,
        kid=payload.kid,
        monthly_amount=payload.monthly_amount,
        percent_of_gross=payload.percent_of_gross,
        total_debt_amount=payload.total_debt_amount,
        deducted_so_far=payload.deducted_so_far,
        active=payload.active,
        start_date=payload.start_date,
        end_date=payload.end_date,
    )
    return _deduction_response(row)


@router.patch(
    "/companies/{company_id}/lonn/trekk/{deduction_id}",
    summary="Update a recurring garnishment or union deduction",
    openapi_extra=key_write("oppdatere trekk i lønn for en ansatt"),
)
async def update_employee_deduction(
    deduction_id: int,
    payload: UpdateEmployeeDeductionRequest,
    context: CurrentCompany,
    db: DbSession,
) -> EmployeeDeductionResponse:
    """Update creditor details, amount/percent, debt cap, dates, or active status of a deduction.

    Security rule 5: API keys cannot set or change ``creditor_account`` (403
    ``not_for_agent_keys``). Refusals: 404 ``employee_deduction_not_found``;
    422 ``invalid_payroll_data``. Needs ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    update_acct = "creditor_account" in payload.model_fields_set
    update_kid = "kid" in payload.model_fields_set
    if context.agent_key is not None and (update_acct or update_kid):
        raise NotForAgentKeysError(
            "en API-nøkkel kan ikke sette eller endre bankkontonummer eller KID for trekkreditor. "
            "Personen må gjøre dette selv i Myntos."
        )
    row = await service.update_employee_deduction(
        db,
        company=context.company,
        deduction_id=deduction_id,
        creditor_name=payload.creditor_name,
        creditor_account=payload.creditor_account,
        update_creditor_account=update_acct,
        kid=payload.kid,
        monthly_amount=payload.monthly_amount,
        update_monthly_amount="monthly_amount" in payload.model_fields_set,
        percent_of_gross=payload.percent_of_gross,
        update_percent_of_gross="percent_of_gross" in payload.model_fields_set,
        total_debt_amount=payload.total_debt_amount,
        update_total_debt_amount="total_debt_amount" in payload.model_fields_set,
        deducted_so_far=payload.deducted_so_far,
        active=payload.active,
        start_date=payload.start_date,
        end_date=payload.end_date,
        clear_end_date=payload.clear_end_date,
    )
    return _deduction_response(row)


@router.delete(
    "/companies/{company_id}/lonn/trekk/{deduction_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a recurring garnishment or union deduction",
    openapi_extra=key_write("slette trekk i lønn for en ansatt"),
)
async def delete_employee_deduction(
    deduction_id: int, context: CurrentCompany, db: DbSession
) -> Response:
    """Delete a recurring deduction definition (historical payroll run snapshots stay intact).

    Refusals: 404 ``employee_deduction_not_found``. Needs ``ledger:write``; keys
    need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_employee_deduction(db, company=context.company, deduction_id=deduction_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/companies/{company_id}/lonn/lonnsarter",
    summary="List custom pay codes (lønnsarter)",
    openapi_extra=KEY_READ,
)
async def list_pay_codes(
    context: CurrentCompany,
    db: DbSession,
    active_only: Annotated[bool, Query()] = False,
) -> list[CustomPayCodeResponse]:
    """List company-defined pay codes (lønnsarter) with NS 4102 accounts and tax/AGA flags.

    Supports ``lonn``, ``tillegg``, ``styrehonorar`` (account ``5330``, no
    feriepenger), ``frilanser`` (account ``5300``, no feriepenger), ``kaar``
    (agricultural føderåd, no AGA/feriepenger), and ``trekk``. Needs
    ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_pay_codes(db, context.company, active_only=active_only)
    return [_pay_code_response(r) for r in rows]


@router.post(
    "/companies/{company_id}/lonn/lonnsarter",
    status_code=status.HTTP_201_CREATED,
    summary="Create a custom pay code (lønnsart)",
    openapi_extra=key_write("opprette egendefinert lønnsart"),
)
async def create_pay_code(
    payload: CreateCustomPayCodeRequest,
    context: CurrentCompany,
    db: DbSession,
) -> CustomPayCodeResponse:
    """Create a custom pay code (lønnsart) for use on variable payroll lines.

    Configures unique ``code`` per company, ``category`` (``lonn``, ``tillegg``,
    ``styrehonorar``, ``frilanser``, ``kaar``, ``trekk``), 4-digit NS 4102
    ``gl_account`` (e.g. ``5000``, ``5330``, ``5090``, ``5990``), AGA liability,
    feriepenger eligibility, taxability, and A-melding ``beskrivelse``.
    Refusals: 409 ``duplicate_pay_code``; 422 ``invalid_payroll_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.create_pay_code(
        db,
        company=context.company,
        code=payload.code,
        name=payload.name,
        category=payload.category,
        gl_account=payload.gl_account,
        aga_liable=payload.aga_liable,
        feriepenger_eligible=payload.feriepenger_eligible,
        taxable=payload.taxable,
        amelding_beskrivelse=payload.amelding_beskrivelse,
        active=payload.active,
    )
    return _pay_code_response(row)


@router.patch(
    "/companies/{company_id}/lonn/lonnsarter/{pay_code_id}",
    summary="Update a custom pay code (lønnsart)",
    openapi_extra=key_write("oppdatere egendefinert lønnsart"),
)
async def update_pay_code(
    pay_code_id: int,
    payload: UpdateCustomPayCodeRequest,
    context: CurrentCompany,
    db: DbSession,
) -> CustomPayCodeResponse:
    """Update name, category, GL account, AGA/feriepenger/tax flags, or active status.

    Refusals: 404 ``pay_code_not_found``; 422 ``invalid_payroll_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.update_pay_code(
        db,
        company=context.company,
        pay_code_id=pay_code_id,
        name=payload.name,
        category=payload.category,
        gl_account=payload.gl_account,
        aga_liable=payload.aga_liable,
        feriepenger_eligible=payload.feriepenger_eligible,
        taxable=payload.taxable,
        amelding_beskrivelse=payload.amelding_beskrivelse,
        active=payload.active,
    )
    return _pay_code_response(row)


@router.delete(
    "/companies/{company_id}/lonn/lonnsarter/{pay_code_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a custom pay code (lønnsart)",
    openapi_extra=key_write("slette egendefinert lønnsart"),
)
async def delete_pay_code(pay_code_id: int, context: CurrentCompany, db: DbSession) -> Response:
    """Delete a custom pay code (already-posted payroll lines keep their snapshotted account/flags).

    Refusals: 404 ``pay_code_not_found``. Needs ``ledger:write``; keys need
    ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_pay_code(db, company=context.company, pay_code_id=pay_code_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
