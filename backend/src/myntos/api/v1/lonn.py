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

from datetime import date, datetime
from decimal import Decimal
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
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.errors import NotForAgentKeysError
from myntos.domain.lonn import aga, feriepenger, nav_refund, pii, service
from myntos.domain.lonn.models import (
    Employee,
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
    skatteetaten_payment_account: str
    pii_configured: bool
    skattekort_available: bool
    systembruker_skattekort_klar: bool
    updated_at: datetime


class UpdatePayrollSettingsRequest(BaseModel):
    underenhet_orgnr: str | None = Field(default=None, max_length=16)
    aga_zone: str = Field(default="1", max_length=8)
    aga_beregningsregel: str = Field(default="generelleNaeringer", max_length=32)
    default_feriepenger_rate: Decimal = Field(default=feriepenger.RATE_FIVE_WEEKS)
    otp_rate: Decimal = Field(default=Decimal("0.0200"))
    otp_provider_name: str | None = Field(default=None, max_length=128)
    otp_provider_orgnr: str | None = Field(default=None, max_length=16)
    default_payday_day: int = Field(default=25, ge=1, le=31)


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


class CreateEmploymentRequest(BaseModel):
    start_date: date
    monthly_salary: Decimal
    arbeidsforhold_id: str | None = Field(default=None, max_length=64)
    employment_type: str = Field(default="ordinaertArbeidsforhold", max_length=64)
    end_date: date | None = None
    end_reason: str | None = Field(default=None, max_length=64)
    occupation_code: str = Field(default="1120105", max_length=16)
    fte_percent: Decimal = Field(default=Decimal("100.00"))
    hours_per_week: Decimal = Field(default=Decimal("37.50"))
    salary_type: str = Field(default="fastloenn", max_length=32)
    remuneration_type: str = Field(default="fastloenn", max_length=32)
    working_time_scheme: str = Field(default="ikkeSkift", max_length=32)
    is_primary: bool = True


class UpdateEmploymentRequest(BaseModel):
    monthly_salary: Decimal | None = None
    fte_percent: Decimal | None = None
    hours_per_week: Decimal | None = None
    occupation_code: str | None = Field(default=None, max_length=16)
    end_date: date | None = None
    clear_end_date: bool = False
    end_reason: str | None = Field(default=None, max_length=64)
    is_primary: bool | None = None


class PayrollLineOverrideRequest(BaseModel):
    employee_id: int
    base_salary: Decimal | None = None
    bonus: Decimal = Decimal("0.00")
    other_taxable: Decimal = Decimal("0.00")
    vacation_deduction: Decimal = Decimal("0.00")
    holiday_pay_payout: Decimal | None = None


class PayrollVariableLineRequest(BaseModel):
    employee_id: int
    kind: str = Field(max_length=24)
    description: str = Field(default="", max_length=255)
    hours: Decimal | None = None
    rate: Decimal | None = None
    amount: Decimal | None = None
    feriepenger_eligible: bool | None = None
    is_net_deduction: bool = False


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
    payday: date | None = None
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
    gross_salary: Decimal
    forskuddstrekk: Decimal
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
    gross_salary: Decimal
    forskuddstrekk: Decimal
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
        gross_salary=line.gross_salary,
        forskuddstrekk=line.forskuddstrekk,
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
            )
            for vl in line.variable_lines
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
        aga_rate=aga.aga_rate(row.aga_zone, beregningsregel=row.aga_beregningsregel),
        default_feriepenger_rate=row.default_feriepenger_rate,
        otp_rate=row.otp_rate,
        otp_provider_name=row.otp_provider_name,
        otp_provider_orgnr=row.otp_provider_orgnr,
        default_payday_day=row.default_payday_day,
        skatteetaten_payment_account=aga.SKATTEETATEN_PAYMENT_ACCOUNT,
        pii_configured=pii.is_pii_encryption_configured(),
        skattekort_available=skattekort_avail,
        systembruker_skattekort_klar=skattekort_avail and sysuser is not None,
        updated_at=row.updated_at,
    )


def _to_overrides(items: list[PayrollLineOverrideRequest]) -> list[service.LineOverrideInput]:
    return [
        service.LineOverrideInput(
            employee_id=item.employee_id,
            base_salary=item.base_salary,
            bonus=item.bonus,
            other_taxable=item.other_taxable,
            vacation_deduction=item.vacation_deduction,
            holiday_pay_payout=item.holiday_pay_payout,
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
    ``default_feriepenger_rate`` (``0.1020``, ``0.1200``, ``0.1250``, or ``0.1430``),
    ``otp_rate`` (0.00 to 0.25), optional OTP provider info, and default payday
    (1-31). Needs ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.upsert_settings(
        db,
        company=context.company,
        user_id=user.id,
        underenhet_orgnr=payload.underenhet_orgnr,
        aga_zone=payload.aga_zone,
        aga_beregningsregel=payload.aga_beregningsregel,
        default_feriepenger_rate=payload.default_feriepenger_rate,
        otp_rate=payload.otp_rate,
        otp_provider_name=payload.otp_provider_name,
        otp_provider_orgnr=payload.otp_provider_orgnr,
        default_payday_day=payload.default_payday_day,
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
    keyed HMAC-SHA256 digest for per-company deduplication.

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
    """Update an employee's name, email, address, feriepenger rate, or active status.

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
    row = await service.create_employment(
        db,
        company=context.company,
        employee_id=employee_id,
        start_date=payload.start_date,
        monthly_salary=payload.monthly_salary,
        arbeidsforhold_id=payload.arbeidsforhold_id,
        employment_type=payload.employment_type,
        end_date=payload.end_date,
        end_reason=payload.end_reason,
        occupation_code=payload.occupation_code,
        fte_percent=payload.fte_percent,
        hours_per_week=payload.hours_per_week,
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
    """Update an existing employment (salary, FTE %, occupation code, or end date).

    Refusals: 404 ``employment_not_found``, 422 ``invalid_payroll_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.update_employment(
        db,
        company=context.company,
        employment_id=employment_id,
        monthly_salary=payload.monthly_salary,
        fte_percent=payload.fte_percent,
        hours_per_week=payload.hours_per_week,
        occupation_code=payload.occupation_code,
        end_date=payload.end_date,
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
    fallback, with optional ``halv_skatt`` in November/December), 2026 zone-based
    AGA (including zone 1a 850 000 kr fribeløp tracking), feriepenger accrual
    (including 60+ 6G cap), OTP pension, hourly/variable lines (``variable_lines``),
    approved AS travel claims (``travel_claim_ids``), optional June holiday-pay
    settlement (``is_june_settlement=true``), and the exact debit/credit lines
    that would hit journal ``LONN``. Stores nothing. Needs ``ledger:write``;
    agent keys run this immediately with ``write`` scope (preview).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    prev = await service.preview_payroll_run(
        db,
        company=context.company,
        year=payload.year,
        month=payload.month,
        payday=payload.payday,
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
                gross_salary=ln.gross_salary,
                forskuddstrekk=ln.forskuddstrekk,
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
                    )
                    for vl in ln.variable_lines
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
    run = await service.create_payroll_run_draft(
        db,
        company=context.company,
        user_id=user.id,
        year=payload.year,
        month=payload.month,
        payday=payload.payday,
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
    return Response(
        content=pdf_bytes,
        media_type=PDF_CONTENT_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
        },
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
