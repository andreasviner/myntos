"""Recurring taxable benefits (naturalytelser), deductions (utleggstrekk), and custom pay codes."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import oslo_today, utc_now
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn import benefits
from myntos.domain.lonn._decimals import MAX_PAYROLL_AMOUNT, check_payroll_decimal
from myntos.domain.lonn._guards import is_valid_pg_int32, reject_nul_required, reject_nul_text
from myntos.domain.lonn.errors import (
    DuplicatePayCodeError,
    EmployeeBenefitNotFoundError,
    EmployeeDeductionNotFoundError,
    InvalidPayrollDataError,
    PayCodeNotFoundError,
)
from myntos.domain.lonn.models import (
    CustomPayCode,
    EmployeeBenefit,
    EmployeeDeduction,
    PayCodeCategory,
)

from ._common import (
    _PAY_CODE_RE,
    _VALID_BENEFIT_KINDS,
    _VALID_DEDUCTION_KINDS,
    _VALID_PAY_CODE_CATEGORIES,
    _validate_bank_or_none,
    _validate_gl_account_code,
)
from .employees import get_employee


async def list_employee_benefits(
    db: AsyncSession,
    company: Company,
    *,
    employee_id: int | None = None,
    active_only: bool = False,
) -> list[EmployeeBenefit]:
    """List recurring taxable benefits (naturalytelser) for ``company``."""
    query = (
        select(EmployeeBenefit)
        .options(selectinload(EmployeeBenefit.employee))
        .where(EmployeeBenefit.company_id == company.id)
        .order_by(
            EmployeeBenefit.active.desc(),
            EmployeeBenefit.start_date.desc(),
            EmployeeBenefit.id,
        )
    )
    if employee_id is not None:
        if not is_valid_pg_int32(employee_id):
            return []
        query = query.where(EmployeeBenefit.employee_id == employee_id)
    if active_only:
        query = query.where(EmployeeBenefit.active.is_(True))
    return list(await db.scalars(query))


async def get_employee_benefit(
    db: AsyncSession, company: Company, benefit_id: int
) -> EmployeeBenefit:
    if not is_valid_pg_int32(benefit_id):
        raise EmployeeBenefitNotFoundError("finner ikke naturalytelsen")
    row = await db.scalar(
        select(EmployeeBenefit)
        .options(selectinload(EmployeeBenefit.employee))
        .where(EmployeeBenefit.id == benefit_id, EmployeeBenefit.company_id == company.id)
    )
    if row is None:
        raise EmployeeBenefitNotFoundError("finner ikke naturalytelsen")
    return row


async def create_employee_benefit(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    benefit_kind: str,
    description: str,
    start_date: date,
    monthly_taxable_value: Decimal | None = None,
    car_list_price: Decimal | None = None,
    car_first_reg_year: int | None = None,
    car_fuel_type: str | None = None,
    active: bool = True,
    end_date: date | None = None,
) -> EmployeeBenefit:
    """Create a taxable non-cash benefit (EKOM, firmabil, forsikring, fri bolig, annet)."""
    emp = await get_employee(db, company, employee_id)
    reject_nul_required(description)
    kind = benefit_kind.strip()
    if kind not in _VALID_BENEFIT_KINDS:
        raise InvalidPayrollDataError(
            f"ugyldig naturalytelsestype «{benefit_kind}». Velg ekom, firmabil, forsikring, "
            "fri_bolig eller annet."
        )
    desc = description.strip()[:255]
    if not desc:
        raise InvalidPayrollDataError("naturalytelsen må ha en beskrivelse")
    if end_date is not None and end_date < start_date:
        raise InvalidPayrollDataError("sluttdato kan ikke være før startdato")
    clean_car_price: Decimal | None = None
    if car_list_price is not None:
        car_list_price = check_payroll_decimal(
            car_list_price,
            error_message="oppgi en gyldig listepris for firmabil i kroner",
            max_abs=MAX_PAYROLL_AMOUNT,
        )
        if car_list_price <= ZERO or quantize_money(car_list_price) <= ZERO:
            raise InvalidPayrollDataError("listepris for firmabil må være større enn 0 kr")
        clean_car_price = quantize_money(car_list_price)
    if car_first_reg_year is not None and not 1950 <= car_first_reg_year <= 2100:
        raise InvalidPayrollDataError("ugyldig førstegangsregistreringsår for firmabil")
    clean_fuel = benefits.normalize_car_fuel_type(car_fuel_type) if kind == "firmabil" else None

    resolved_val = benefits.resolve_benefit_monthly_value(
        benefit_kind=kind,
        monthly_taxable_value=monthly_taxable_value,
        car_list_price=clean_car_price,
        car_first_reg_year=car_first_reg_year,
        car_fuel_type=clean_fuel,
        year=start_date.year,
    )
    now = utc_now()
    row = EmployeeBenefit(
        company_id=company.id,
        employee_id=emp.id,
        benefit_kind=kind,
        description=desc,
        monthly_taxable_value=resolved_val,
        car_list_price=clean_car_price,
        car_first_reg_year=car_first_reg_year,
        car_fuel_type=clean_fuel,
        active=active,
        start_date=start_date,
        end_date=end_date,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    await db.flush()
    return await get_employee_benefit(db, company, row.id)


def _display_year_for_benefit(row: EmployeeBenefit, today: date) -> int:
    """Income year to show or recalculate a benefit's statutory value against.

    Ended benefits stay anchored to their end year; ongoing benefits use the
    current income year (or the start year if scheduled in the future) so cars
    crossing the 3-year FSFIN § 5-13-5 threshold reflect the 75 % basis.
    """
    if row.end_date is not None and row.end_date < today:
        return row.end_date.year
    return max(row.start_date.year, today.year)


def effective_benefit_monthly_value(
    row: EmployeeBenefit,
    *,
    year: int | None = None,
) -> Decimal:
    """Return the effective monthly taxable value of ``row`` for ``year`` (default current year)."""
    today = oslo_today()
    target_year = year if year is not None else _display_year_for_benefit(row, today)
    return benefits.resolve_benefit_for_year(
        benefit_kind=row.benefit_kind,
        stored_monthly_value=row.monthly_taxable_value,
        car_list_price=row.car_list_price,
        car_first_reg_year=row.car_first_reg_year,
        car_fuel_type=row.car_fuel_type,
        start_year=row.start_date.year,
        year=target_year,
        reference_year=today.year,
    ).monthly_taxable_value


async def update_employee_benefit(
    db: AsyncSession,
    *,
    company: Company,
    benefit_id: int,
    description: str | None = None,
    monthly_taxable_value: Decimal | None = None,
    car_list_price: Decimal | None = None,
    car_first_reg_year: int | None = None,
    car_fuel_type: str | None = None,
    update_car_fuel_type: bool = False,
    recalculate_value: bool = False,
    year: int | None = None,
    active: bool | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    clear_end_date: bool = False,
) -> EmployeeBenefit:
    row = await get_employee_benefit(db, company, benefit_id)
    today = oslo_today()
    prev_start_year = row.start_date.year
    prev_target_year = year if year is not None else _display_year_for_benefit(row, today)
    was_statutory_firmabil = (
        row.benefit_kind == "firmabil"
        and row.car_list_price is not None
        and benefits.is_statutory_firmabil_value(
            row.monthly_taxable_value,
            car_list_price=row.car_list_price,
            car_first_reg_year=row.car_first_reg_year,
            car_fuel_type=row.car_fuel_type,
            start_year=prev_start_year,
            target_year=prev_target_year,
            reference_year=today.year,
        )
    )
    if description is not None:
        reject_nul_required(description)
        cleaned = description.strip()[:255]
        if not cleaned:
            raise InvalidPayrollDataError("naturalytelsen må ha en beskrivelse")
        row.description = cleaned
    if start_date is not None:
        row.start_date = start_date
    if clear_end_date:
        row.end_date = None
    elif end_date is not None:
        row.end_date = end_date
    if row.end_date is not None and row.end_date < row.start_date:
        raise InvalidPayrollDataError("sluttdato kan ikke være før startdato")

    car_params_changed = False
    next_target_year = year if year is not None else _display_year_for_benefit(row, today)
    if next_target_year != prev_target_year:
        car_params_changed = True
    if car_list_price is not None:
        car_list_price = check_payroll_decimal(
            car_list_price,
            error_message="oppgi en gyldig listepris for firmabil i kroner",
            max_abs=MAX_PAYROLL_AMOUNT,
        )
        if car_list_price <= ZERO or quantize_money(car_list_price) <= ZERO:
            raise InvalidPayrollDataError("listepris for firmabil må være større enn 0 kr")
        new_price = quantize_money(car_list_price)
        if new_price != row.car_list_price:
            car_params_changed = True
        row.car_list_price = new_price
    if car_first_reg_year is not None:
        if not 1950 <= car_first_reg_year <= 2100:
            raise InvalidPayrollDataError("ugyldig førstegangsregistreringsår for firmabil")
        if car_first_reg_year != row.car_first_reg_year:
            car_params_changed = True
        row.car_first_reg_year = car_first_reg_year
    if update_car_fuel_type or car_fuel_type is not None:
        normalized_fuel = benefits.normalize_car_fuel_type(car_fuel_type)
        clean_fuel = normalized_fuel if row.benefit_kind == "firmabil" else None
        if clean_fuel != row.car_fuel_type:
            car_params_changed = True
        row.car_fuel_type = clean_fuel
    auto_recalculate = (
        car_params_changed and monthly_taxable_value is None and was_statutory_firmabil
    )
    if recalculate_value or auto_recalculate or monthly_taxable_value is not None:
        row.monthly_taxable_value = benefits.resolve_benefit_monthly_value(
            benefit_kind=row.benefit_kind,
            monthly_taxable_value=(
                None if (recalculate_value or auto_recalculate) else monthly_taxable_value
            ),
            car_list_price=row.car_list_price,
            car_first_reg_year=row.car_first_reg_year,
            car_fuel_type=row.car_fuel_type,
            year=next_target_year,
        )
    if active is not None:
        row.active = active
    row.updated_at = utc_now()
    await db.flush()
    return row


async def delete_employee_benefit(db: AsyncSession, *, company: Company, benefit_id: int) -> None:
    row = await get_employee_benefit(db, company, benefit_id)
    await db.delete(row)
    await db.flush()


# --- Utleggstrekk / Bidragstrekk / Fagforening (EmployeeDeduction) ----------------------


async def list_employee_deductions(
    db: AsyncSession,
    company: Company,
    *,
    employee_id: int | None = None,
    active_only: bool = False,
) -> list[EmployeeDeduction]:
    """List recurring post-tax employee deductions (utleggstrekk, bidragstrekk, fagforening)."""
    query = (
        select(EmployeeDeduction)
        .options(selectinload(EmployeeDeduction.employee))
        .where(EmployeeDeduction.company_id == company.id)
        .order_by(
            EmployeeDeduction.active.desc(),
            EmployeeDeduction.start_date.desc(),
            EmployeeDeduction.id,
        )
    )
    if employee_id is not None:
        if not is_valid_pg_int32(employee_id):
            return []
        query = query.where(EmployeeDeduction.employee_id == employee_id)
    if active_only:
        query = query.where(EmployeeDeduction.active.is_(True))
    return list(await db.scalars(query))


async def get_employee_deduction(
    db: AsyncSession, company: Company, deduction_id: int
) -> EmployeeDeduction:
    if not is_valid_pg_int32(deduction_id):
        raise EmployeeDeductionNotFoundError("finner ikke lønnstrekket")
    row = await db.scalar(
        select(EmployeeDeduction)
        .options(selectinload(EmployeeDeduction.employee))
        .where(EmployeeDeduction.id == deduction_id, EmployeeDeduction.company_id == company.id)
    )
    if row is None:
        raise EmployeeDeductionNotFoundError("finner ikke lønnstrekket")
    return row


def _validate_deduction_amounts(
    *,
    monthly_amount: Decimal | None,
    percent_of_gross: Decimal | None,
    total_debt_amount: Decimal | None,
    deducted_so_far: Decimal,
) -> tuple[Decimal | None, Decimal | None, Decimal | None, Decimal]:
    if monthly_amount is None and percent_of_gross is None:
        raise InvalidPayrollDataError(
            "trekket må ha enten et fast månedsbeløp eller en prosentsats av bruttolønn"
        )
    if monthly_amount is not None and percent_of_gross is not None:
        raise InvalidPayrollDataError(
            "oppgi enten fast månedsbeløp eller prosentsats av bruttolønn, ikke begge samtidig"
        )
    clean_mo: Decimal | None = None
    clean_pct: Decimal | None = None
    if monthly_amount is not None:
        monthly_amount = check_payroll_decimal(
            monthly_amount,
            error_message="oppgi et gyldig månedlig trekkbeløp i kroner",
            max_abs=MAX_PAYROLL_AMOUNT,
        )
        if monthly_amount <= ZERO:
            raise InvalidPayrollDataError("månedlig trekkbeløp må være større enn 0 kr")
        clean_mo = quantize_money(monthly_amount)
        if clean_mo <= ZERO:
            raise InvalidPayrollDataError("månedlig trekkbeløp må være større enn 0 kr")
    if percent_of_gross is not None:
        percent_of_gross = check_payroll_decimal(
            percent_of_gross,
            error_message="trekkprosent må være mellom 0 og 100",
            max_abs=Decimal("100"),
        )
        if percent_of_gross <= ZERO or percent_of_gross > Decimal("100"):
            raise InvalidPayrollDataError("trekkprosent må være mellom 0 og 100")
        clean_pct = percent_of_gross.quantize(Decimal("0.01"))
        if clean_pct <= ZERO or clean_pct > Decimal("100"):
            raise InvalidPayrollDataError("trekkprosent må være mellom 0 og 100")
    clean_debt: Decimal | None = None
    if total_debt_amount is not None:
        total_debt_amount = check_payroll_decimal(
            total_debt_amount,
            error_message="oppgi et gyldig samlet gjeldsbeløp i kroner",
            max_abs=MAX_PAYROLL_AMOUNT,
        )
        if total_debt_amount <= ZERO:
            raise InvalidPayrollDataError("samlet gjeldsbeløp må være over 0")
        clean_debt = quantize_money(total_debt_amount)
        if clean_debt <= ZERO:
            raise InvalidPayrollDataError("samlet gjeldsbeløp må være over 0")
    deducted_so_far = check_payroll_decimal(
        deducted_so_far,
        error_message="oppgi et gyldig trukket beløp hittil i kroner",
        max_abs=MAX_PAYROLL_AMOUNT,
    )
    if deducted_so_far < ZERO:
        raise InvalidPayrollDataError("trukket hittil kan ikke være negativt")
    return clean_mo, clean_pct, clean_debt, quantize_money(deducted_so_far)


async def create_employee_deduction(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    deduction_kind: str,
    creditor_name: str,
    start_date: date,
    creditor_account: str | None = None,
    kid: str | None = None,
    monthly_amount: Decimal | None = None,
    percent_of_gross: Decimal | None = None,
    total_debt_amount: Decimal | None = None,
    deducted_so_far: Decimal = ZERO,
    active: bool = True,
    end_date: date | None = None,
) -> EmployeeDeduction:
    """Create a recurring garnishment, alimony, or union deduction for an employee."""
    emp = await get_employee(db, company, employee_id)
    reject_nul_required(creditor_name)
    reject_nul_text(kid)
    kind = deduction_kind.strip()
    if kind not in _VALID_DEDUCTION_KINDS:
        raise InvalidPayrollDataError(
            f"ugyldig trekktype «{deduction_kind}». Velg utleggstrekk, bidragstrekk, "
            "fagforening eller annet_trekk."
        )
    cred = creditor_name.strip()[:255]
    if not cred:
        raise InvalidPayrollDataError("kreditor / mottaker av trekket må oppgis")
    if end_date is not None and end_date < start_date:
        raise InvalidPayrollDataError("sluttdato kan ikke være før startdato")
    clean_acct = _validate_bank_or_none(creditor_account)
    clean_mo, clean_pct, clean_debt, clean_so_far = _validate_deduction_amounts(
        monthly_amount=monthly_amount,
        percent_of_gross=percent_of_gross,
        total_debt_amount=total_debt_amount,
        deducted_so_far=deducted_so_far,
    )
    now = utc_now()
    row = EmployeeDeduction(
        company_id=company.id,
        employee_id=emp.id,
        deduction_kind=kind,
        creditor_name=cred,
        creditor_account=clean_acct,
        kid=(kid or "").strip()[:32] or None,
        monthly_amount=clean_mo,
        percent_of_gross=clean_pct,
        total_debt_amount=clean_debt,
        deducted_so_far=clean_so_far,
        active=active,
        start_date=start_date,
        end_date=end_date,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    await db.flush()
    return await get_employee_deduction(db, company, row.id)


async def update_employee_deduction(
    db: AsyncSession,
    *,
    company: Company,
    deduction_id: int,
    creditor_name: str | None = None,
    creditor_account: str | None = None,
    update_creditor_account: bool = False,
    kid: str | None = None,
    monthly_amount: Decimal | None = None,
    update_monthly_amount: bool = False,
    percent_of_gross: Decimal | None = None,
    update_percent_of_gross: bool = False,
    total_debt_amount: Decimal | None = None,
    update_total_debt_amount: bool = False,
    deducted_so_far: Decimal | None = None,
    active: bool | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    clear_end_date: bool = False,
) -> EmployeeDeduction:
    row = await get_employee_deduction(db, company, deduction_id)
    reject_nul_text(creditor_name)
    reject_nul_text(kid)
    if creditor_name is not None:
        cleaned = creditor_name.strip()[:255]
        if not cleaned:
            raise InvalidPayrollDataError("kreditor / mottaker av trekket må oppgis")
        row.creditor_name = cleaned
    if update_creditor_account:
        row.creditor_account = _validate_bank_or_none(creditor_account)
    if kid is not None:
        row.kid = kid.strip()[:32] or None
    if start_date is not None:
        row.start_date = start_date
    if clear_end_date:
        row.end_date = None
    elif end_date is not None:
        row.end_date = end_date
    if row.end_date is not None and row.end_date < row.start_date:
        raise InvalidPayrollDataError("sluttdato kan ikke være før startdato")

    next_mo = monthly_amount if update_monthly_amount else row.monthly_amount
    next_pct = percent_of_gross if update_percent_of_gross else row.percent_of_gross
    next_debt = total_debt_amount if update_total_debt_amount else row.total_debt_amount
    next_so_far = deducted_so_far if deducted_so_far is not None else row.deducted_so_far
    clean_mo, clean_pct, clean_debt, clean_so_far = _validate_deduction_amounts(
        monthly_amount=next_mo,
        percent_of_gross=next_pct,
        total_debt_amount=next_debt,
        deducted_so_far=next_so_far,
    )
    row.monthly_amount = clean_mo
    row.percent_of_gross = clean_pct
    row.total_debt_amount = clean_debt
    row.deducted_so_far = clean_so_far
    if active is not None:
        row.active = active
    row.updated_at = utc_now()
    await db.flush()
    return row


async def delete_employee_deduction(
    db: AsyncSession, *, company: Company, deduction_id: int
) -> None:
    row = await get_employee_deduction(db, company, deduction_id)
    await db.delete(row)
    await db.flush()


async def list_pay_codes(
    db: AsyncSession, company: Company, *, active_only: bool = False
) -> list[CustomPayCode]:
    """List company-defined pay codes (lønnsarter)."""
    query = (
        select(CustomPayCode)
        .where(CustomPayCode.company_id == company.id)
        .order_by(CustomPayCode.active.desc(), CustomPayCode.code.asc(), CustomPayCode.id)
    )
    if active_only:
        query = query.where(CustomPayCode.active.is_(True))
    return list(await db.scalars(query))


async def get_pay_code(db: AsyncSession, company: Company, pay_code_id: int) -> CustomPayCode:
    if not is_valid_pg_int32(pay_code_id):
        raise PayCodeNotFoundError("finner ikke lønnsarten")
    row = await db.scalar(
        select(CustomPayCode).where(
            CustomPayCode.id == pay_code_id, CustomPayCode.company_id == company.id
        )
    )
    if row is None:
        raise PayCodeNotFoundError("finner ikke lønnsarten")
    return row


async def create_pay_code(
    db: AsyncSession,
    *,
    company: Company,
    code: str,
    name: str,
    category: str,
    gl_account: str,
    aga_liable: bool | None = None,
    feriepenger_eligible: bool | None = None,
    taxable: bool = True,
    amelding_beskrivelse: str | None = None,
    active: bool = True,
) -> CustomPayCode:
    """Create a custom pay code (lønnsart) for ``company``."""
    reject_nul_required(name)
    reject_nul_text(amelding_beskrivelse)
    clean_code = code.strip().upper()
    if not _PAY_CODE_RE.match(clean_code):
        raise InvalidPayrollDataError(
            "kode for lønnsart må være 1-32 tegn (bokstaver, tall, bindestrek eller understrek)"
        )
    clean_name = name.strip()[:120]
    if not clean_name:
        raise InvalidPayrollDataError("lønnsarten må ha et navn")
    cat = category.strip()
    if cat not in _VALID_PAY_CODE_CATEGORIES:
        raise InvalidPayrollDataError(
            f"ugyldig kategori «{category}». Velg lonn, tillegg, styrehonorar, frilanser, "
            "kaar eller trekk."
        )
    clean_acct = _validate_gl_account_code(gl_account)

    default_fp = cat not in (
        PayCodeCategory.STYREHONORAR.value,
        PayCodeCategory.FRILANSER.value,
        PayCodeCategory.KAAR.value,
    )
    default_aga = cat != PayCodeCategory.KAAR.value
    default_am = {
        PayCodeCategory.LONN.value: "fastloenn",
        PayCodeCategory.TILLEGG.value: "annet",
        PayCodeCategory.STYREHONORAR.value: "styrehonorarOgGodtgjoerelseIVerv",
        PayCodeCategory.FRILANSER.value: "honorarAkkordProsentEllerProvisjonsloenn",
        PayCodeCategory.KAAR.value: "annet",
        PayCodeCategory.TREKK.value: "annet",
    }[cat]
    clean_am = (amelding_beskrivelse or "").strip()[:64] or default_am

    existing = await db.scalar(
        select(CustomPayCode.id).where(
            CustomPayCode.company_id == company.id, CustomPayCode.code == clean_code
        )
    )
    if existing is not None:
        raise DuplicatePayCodeError(f"lønnsart med kode «{clean_code}» finnes allerede i selskapet")

    now = utc_now()
    row = CustomPayCode(
        company_id=company.id,
        code=clean_code,
        name=clean_name,
        category=cat,
        gl_account=clean_acct,
        aga_liable=default_aga if aga_liable is None else aga_liable,
        feriepenger_eligible=default_fp if feriepenger_eligible is None else feriepenger_eligible,
        taxable=taxable,
        amelding_beskrivelse=clean_am,
        active=active,
        created_at=now,
        updated_at=now,
    )
    try:
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except IntegrityError as err:
        raise DuplicatePayCodeError(
            f"lønnsart med kode «{clean_code}» finnes allerede i selskapet"
        ) from err
    return row


async def update_pay_code(
    db: AsyncSession,
    *,
    company: Company,
    pay_code_id: int,
    name: str | None = None,
    category: str | None = None,
    gl_account: str | None = None,
    aga_liable: bool | None = None,
    feriepenger_eligible: bool | None = None,
    taxable: bool | None = None,
    amelding_beskrivelse: str | None = None,
    active: bool | None = None,
) -> CustomPayCode:
    row = await get_pay_code(db, company, pay_code_id)
    reject_nul_text(name)
    reject_nul_text(amelding_beskrivelse)
    if name is not None:
        cleaned = name.strip()[:120]
        if not cleaned:
            raise InvalidPayrollDataError("lønnsarten må ha et navn")
        row.name = cleaned
    if category is not None:
        cat = category.strip()
        if cat not in _VALID_PAY_CODE_CATEGORIES:
            raise InvalidPayrollDataError(
                f"ugyldig kategori «{category}». Velg lonn, tillegg, styrehonorar, frilanser, "
                "kaar eller trekk."
            )
        row.category = cat
    if gl_account is not None:
        row.gl_account = _validate_gl_account_code(gl_account)
    if aga_liable is not None:
        row.aga_liable = aga_liable
    if feriepenger_eligible is not None:
        row.feriepenger_eligible = feriepenger_eligible
    if taxable is not None:
        row.taxable = taxable
    if amelding_beskrivelse is not None:
        cleaned_am = amelding_beskrivelse.strip()[:64]
        if not cleaned_am:
            raise InvalidPayrollDataError("a-meldingsbeskrivelse kan ikke være tom")
        row.amelding_beskrivelse = cleaned_am
    if active is not None:
        row.active = active
    row.updated_at = utc_now()
    await db.flush()
    return row


async def delete_pay_code(db: AsyncSession, *, company: Company, pay_code_id: int) -> None:
    row = await get_pay_code(db, company, pay_code_id)
    await db.delete(row)
    await db.flush()
