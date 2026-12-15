"""Recurring employee benefits (naturalytelser), deductions (trekk), and custom pay codes."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field

from myntos.api.deps import KEY_READ, CurrentCompany, DbSession, key_write
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.errors import NotForAgentKeysError
from myntos.domain.lonn import service
from myntos.domain.lonn.models import CustomPayCode, EmployeeBenefit, EmployeeDeduction

router = APIRouter()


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
