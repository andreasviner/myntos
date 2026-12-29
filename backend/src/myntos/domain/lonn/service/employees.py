"""Employee, employment, and Ansattportal user-link management."""

from __future__ import annotations

import re
from collections.abc import Collection
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.core.config import Settings
from myntos.domain.identity.models import CompanyMembership
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn import feriepenger, pii
from myntos.domain.lonn._decimals import MAX_PAYROLL_AMOUNT, check_payroll_decimal
from myntos.domain.lonn._guards import is_valid_pg_int32, reject_nul_required, reject_nul_text
from myntos.domain.lonn.errors import (
    DuplicateEmployeeError,
    EmployeeNotFoundError,
    EmploymentNotFoundError,
    InvalidPayrollDataError,
    PayrollRunConflictError,
)
from myntos.domain.lonn.models import Employee, Employment, EmploymentType

from ._common import (
    _VALID_EMPLOYMENT_TYPES,
    _VALID_SALARY_TYPES,
    _validate_bank_or_none,
    _validate_country,
    _validate_occupation_code,
    _validate_standing_extra_tax_amount,
    _validate_standing_extra_tax_min_percent,
)

# Matches Skatteetaten's A02 XSD pattern for arbeidsforholdId.
_ARBEIDSFORHOLD_ID_RE = re.compile(r"^[0-9a-zA-Z_.-]{1,64}$")


async def list_employees(
    db: AsyncSession, company: Company, *, include_inactive: bool = False
) -> list[Employee]:
    query = (
        select(Employee)
        .options(selectinload(Employee.employments), selectinload(Employee.tax_cards))
        .where(Employee.company_id == company.id)
        .order_by(Employee.is_active.desc(), Employee.full_name, Employee.id)
    )
    if not include_inactive:
        query = query.where(Employee.is_active.is_(True))
    return list(await db.scalars(query))


async def get_employee(db: AsyncSession, company: Company, employee_id: int) -> Employee:
    if not is_valid_pg_int32(employee_id):
        raise EmployeeNotFoundError("finner ikke den ansatte")
    emp = await db.scalar(
        select(Employee)
        .options(selectinload(Employee.employments), selectinload(Employee.tax_cards))
        .where(Employee.id == employee_id, Employee.company_id == company.id)
    )
    if emp is None:
        raise EmployeeNotFoundError("finner ikke den ansatte")
    return emp


async def resolve_employee_id(
    db: AsyncSession, company: Company, employee_id: int | None
) -> int | None:
    """Verify an optional ``employee_id`` belongs to ``company`` (404 across companies)."""
    if employee_id is None:
        return None
    if not is_valid_pg_int32(employee_id):
        raise EmployeeNotFoundError("finner ikke den ansatte i dette selskapet")
    found = await db.scalar(
        select(Employee.id).where(Employee.id == employee_id, Employee.company_id == company.id)
    )
    if found is None:
        raise EmployeeNotFoundError("finner ikke den ansatte i dette selskapet")
    return int(found)


async def create_employee(
    db: AsyncSession,
    *,
    company: Company,
    full_name: str,
    fnr: str,
    employee_number: str | None = None,
    email: str | None = None,
    bank_account: str | None = None,
    birth_date: date | None = None,
    address_line: str | None = None,
    postal_code: str | None = None,
    city: str | None = None,
    country_code: str = "NO",
    feriepenger_rate: Decimal | None = None,
    extra_tax_amount: Decimal | None = None,
    extra_tax_min_percent: Decimal | None = None,
    settings: Settings | None = None,
) -> Employee:
    """Validate, encrypt ``fnr``, and create an employee on ``company``."""
    require_company_orgnr(company, feature="Lønn, skattekort og A-melding")
    reject_nul_required(full_name)
    for opt_text in (employee_number, email, address_line, postal_code, city):
        reject_nul_text(opt_text)
    name = full_name.strip()
    if not name:
        raise InvalidPayrollDataError("den ansatte må ha et navn")
    clean_fnr = pii.validate_fnr(fnr)
    encrypted = pii.seal_fnr(clean_fnr, settings=settings)
    digest = pii.fnr_hmac(company.id, clean_fnr, settings=settings)
    masked = pii.mask_fnr(clean_fnr)
    derived_birth = birth_date or pii.birth_date_from_fnr(clean_fnr)
    clean_bank = _validate_bank_or_none(bank_account)
    clean_country = _validate_country(country_code)
    clean_fp = (
        feriepenger.validate_feriepenger_rate(feriepenger_rate)
        if feriepenger_rate is not None
        else None
    )
    clean_extra_amt = _validate_standing_extra_tax_amount(extra_tax_amount)
    clean_extra_pct = _validate_standing_extra_tax_min_percent(extra_tax_min_percent)

    hmac_candidates = pii.fnr_hmac_candidates(company.id, clean_fnr, settings=settings)
    existing = await db.scalar(
        select(Employee.id).where(
            Employee.company_id == company.id,
            Employee.fnr_hmac.in_(hmac_candidates),
        )
    )
    if existing is not None:
        raise DuplicateEmployeeError(
            "det finnes allerede en ansatt med dette fødselsnummeret i selskapet"
        )

    now = utc_now()
    employee = Employee(
        company_id=company.id,
        employee_number=(employee_number or "").strip()[:32] or None,
        full_name=name[:255],
        email=(email or "").strip()[:255] or None,
        bank_account=clean_bank,
        fnr_encrypted=encrypted,
        fnr_hmac=digest,
        fnr_masked=masked,
        birth_date=derived_birth,
        address_line=(address_line or "").strip()[:255] or None,
        postal_code=(postal_code or "").strip()[:16] or None,
        city=(city or "").strip()[:128] or None,
        country_code=clean_country,
        extra_tax_amount=clean_extra_amt,
        extra_tax_min_percent=clean_extra_pct,
        feriepenger_rate=clean_fp,
        is_active=True,
        created_at=now,
        updated_at=now,
        employments=[],
        tax_cards=[],
    )
    try:
        async with db.begin_nested():
            db.add(employee)
            await db.flush()
    except IntegrityError as err:
        raise DuplicateEmployeeError(
            "det finnes allerede en ansatt med dette fødselsnummeret i selskapet"
        ) from err
    return employee


async def update_employee(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    full_name: str | None = None,
    employee_number: str | None = None,
    email: str | None = None,
    bank_account: str | None = None,
    update_bank_account: bool = False,
    birth_date: date | None = None,
    address_line: str | None = None,
    postal_code: str | None = None,
    city: str | None = None,
    country_code: str | None = None,
    feriepenger_rate: Decimal | None = None,
    clear_feriepenger_rate: bool = False,
    extra_tax_amount: Decimal | None = None,
    update_extra_tax_amount: bool = False,
    clear_extra_tax_amount: bool = False,
    extra_tax_min_percent: Decimal | None = None,
    update_extra_tax_min_percent: bool = False,
    clear_extra_tax_min_percent: bool = False,
    is_active: bool | None = None,
    clear_fields: Collection[str] = (),
) -> Employee:
    emp = await get_employee(db, company, employee_id)
    for opt_text in (full_name, employee_number, email, address_line, postal_code, city):
        reject_nul_text(opt_text)
    clear_set = frozenset(clear_fields)
    if full_name is not None:
        cleaned = full_name.strip()
        if not cleaned:
            raise InvalidPayrollDataError("den ansatte må ha et navn")
        emp.full_name = cleaned[:255]
    if employee_number is not None:
        emp.employee_number = employee_number.strip()[:32] or None
    elif "employee_number" in clear_set:
        emp.employee_number = None
    if email is not None:
        emp.email = email.strip()[:255] or None
    elif "email" in clear_set:
        emp.email = None
    if update_bank_account:
        emp.bank_account = _validate_bank_or_none(bank_account)
    if birth_date is not None:
        emp.birth_date = birth_date
    elif "birth_date" in clear_set:
        emp.birth_date = None
    if address_line is not None:
        emp.address_line = address_line.strip()[:255] or None
    elif "address_line" in clear_set:
        emp.address_line = None
    if postal_code is not None:
        emp.postal_code = postal_code.strip()[:16] or None
    elif "postal_code" in clear_set:
        emp.postal_code = None
    if city is not None:
        emp.city = city.strip()[:128] or None
    elif "city" in clear_set:
        emp.city = None
    if country_code is not None:
        emp.country_code = _validate_country(country_code)
    if clear_feriepenger_rate:
        emp.feriepenger_rate = None
    elif feriepenger_rate is not None:
        emp.feriepenger_rate = feriepenger.validate_feriepenger_rate(feriepenger_rate)
    if clear_extra_tax_amount:
        emp.extra_tax_amount = None
    elif update_extra_tax_amount or extra_tax_amount is not None:
        emp.extra_tax_amount = _validate_standing_extra_tax_amount(extra_tax_amount)
    if clear_extra_tax_min_percent:
        emp.extra_tax_min_percent = None
    elif update_extra_tax_min_percent or extra_tax_min_percent is not None:
        emp.extra_tax_min_percent = _validate_standing_extra_tax_min_percent(extra_tax_min_percent)
    if is_active is not None:
        emp.is_active = is_active
    emp.updated_at = utc_now()
    await db.flush()
    return emp


async def create_employment(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    start_date: date,
    monthly_salary: Decimal,
    arbeidsforhold_id: str | None = None,
    employment_type: str = EmploymentType.ORDINAERT.value,
    end_date: date | None = None,
    end_reason: str | None = None,
    occupation_code: str | None = None,
    fte_percent: Decimal = Decimal("100.00"),
    hours_per_week: Decimal = Decimal("37.50"),
    salary_type: str = "fastloenn",
    remuneration_type: str | None = None,
    working_time_scheme: str = "ikkeSkift",
    is_primary: bool = True,
) -> Employment:
    emp = await get_employee(db, company, employee_id)
    for opt_text in (end_reason, remuneration_type, working_time_scheme):
        reject_nul_text(opt_text)
    if employment_type not in _VALID_EMPLOYMENT_TYPES:
        raise InvalidPayrollDataError(f"ugyldig arbeidsforholdstype «{employment_type}»")
    if salary_type not in _VALID_SALARY_TYPES:
        raise InvalidPayrollDataError(f"ugyldig lønnstype «{salary_type}»")
    monthly_salary = check_payroll_decimal(
        monthly_salary,
        error_message="oppgi en gyldig fast månedslønn (skriv 0 ved ren timelønn)",
        max_abs=MAX_PAYROLL_AMOUNT,
    )
    if monthly_salary < ZERO:
        raise InvalidPayrollDataError("månedslønn kan ikke være negativ")
    fte_percent = check_payroll_decimal(
        fte_percent,
        error_message="stillingsprosent må være mellom 0 og 100",
        max_abs=Decimal("100"),
    )
    if fte_percent < ZERO or fte_percent > Decimal("100"):
        raise InvalidPayrollDataError("stillingsprosent må være mellom 0 og 100")
    hours_per_week = check_payroll_decimal(
        hours_per_week,
        error_message="oppgi et gyldig antall timer per uke for 100 % stilling",
        max_abs=Decimal("168"),
    )
    if hours_per_week <= ZERO or hours_per_week > Decimal("168"):
        raise InvalidPayrollDataError("antall timer per uke for 100 % stilling må være over 0")
    clean_hours = hours_per_week.quantize(Decimal("0.01"))
    if clean_hours <= ZERO or clean_hours > Decimal("168"):
        raise InvalidPayrollDataError("antall timer per uke for 100 % stilling må være over 0")
    if end_date is not None and end_date < start_date:
        raise InvalidPayrollDataError("sluttdato kan ikke være før startdato")
    clean_occ = _validate_occupation_code(occupation_code)
    resolved_remun = (remuneration_type or "").strip()[:32] or salary_type

    af_id = (arbeidsforhold_id or "").strip()[:64]
    if af_id:
        if not _ARBEIDSFORHOLD_ID_RE.match(af_id):
            raise InvalidPayrollDataError(
                "arbeidsforhold-ID kan bare inneholde bokstaver (A-Z), tall og tegnene _, . eller -"
            )
    else:
        used_ids = {e.arbeidsforhold_id for e in emp.employments}
        seq = len(emp.employments) + 1
        af_id = f"AF-{emp.id}-{seq}"
        while af_id in used_ids:
            seq += 1
            af_id = f"AF-{emp.id}-{seq}"

    now = utc_now()
    employment = Employment(
        company_id=company.id,
        employee_id=emp.id,
        arbeidsforhold_id=af_id,
        employment_type=employment_type,
        start_date=start_date,
        end_date=end_date,
        end_reason=(end_reason or "").strip()[:64] or None,
        occupation_code=clean_occ,
        fte_percent=fte_percent.quantize(Decimal("0.01")),
        hours_per_week=clean_hours,
        salary_type=salary_type,
        monthly_salary=quantize_money(monthly_salary),
        remuneration_type=resolved_remun,
        working_time_scheme=(working_time_scheme or "ikkeSkift").strip()[:32],
        is_primary=is_primary,
        created_at=now,
        updated_at=now,
    )
    try:
        async with db.begin_nested():
            db.add(employment)
            await db.flush()
    except IntegrityError as err:
        raise PayrollRunConflictError(
            f"arbeidsforhold-ID «{af_id}» er allerede i bruk i dette selskapet"
        ) from err
    return employment


async def get_employment(db: AsyncSession, company: Company, employment_id: int) -> Employment:
    if not is_valid_pg_int32(employment_id):
        raise EmploymentNotFoundError("finner ikke arbeidsforholdet")
    row = await db.scalar(
        select(Employment).where(
            Employment.id == employment_id, Employment.company_id == company.id
        )
    )
    if row is None:
        raise EmploymentNotFoundError("finner ikke arbeidsforholdet")
    return row


async def update_employment(
    db: AsyncSession,
    *,
    company: Company,
    employment_id: int,
    start_date: date | None = None,
    monthly_salary: Decimal | None = None,
    fte_percent: Decimal | None = None,
    hours_per_week: Decimal | None = None,
    occupation_code: str | None = None,
    update_occupation_code: bool = False,
    salary_type: str | None = None,
    remuneration_type: str | None = None,
    end_date: date | None = None,
    clear_end_date: bool = False,
    end_reason: str | None = None,
    is_primary: bool | None = None,
) -> Employment:
    emp = await get_employment(db, company, employment_id)
    for opt_text in (remuneration_type, end_reason):
        reject_nul_text(opt_text)
    effective_start = start_date if start_date is not None else emp.start_date
    effective_end = None if clear_end_date else (end_date if end_date is not None else emp.end_date)
    if effective_end is not None and effective_end < effective_start:
        raise InvalidPayrollDataError("sluttdato kan ikke være før startdato")
    if start_date is not None:
        emp.start_date = start_date
    if monthly_salary is not None:
        monthly_salary = check_payroll_decimal(
            monthly_salary,
            error_message="oppgi en gyldig fast månedslønn (skriv 0 ved ren timelønn)",
            max_abs=MAX_PAYROLL_AMOUNT,
        )
        if monthly_salary < ZERO:
            raise InvalidPayrollDataError("månedslønn kan ikke være negativ")
        emp.monthly_salary = quantize_money(monthly_salary)
    if fte_percent is not None:
        fte_percent = check_payroll_decimal(
            fte_percent,
            error_message="stillingsprosent må være mellom 0 og 100",
            max_abs=Decimal("100"),
        )
        if fte_percent < ZERO or fte_percent > Decimal("100"):
            raise InvalidPayrollDataError("stillingsprosent må være mellom 0 og 100")
        emp.fte_percent = fte_percent.quantize(Decimal("0.01"))
    if hours_per_week is not None:
        hours_per_week = check_payroll_decimal(
            hours_per_week,
            error_message="oppgi et gyldig antall timer per uke for 100 % stilling",
            max_abs=Decimal("168"),
        )
        if hours_per_week <= ZERO or hours_per_week > Decimal("168"):
            raise InvalidPayrollDataError("antall timer per uke for 100 % stilling må være over 0")
        clean_hours = hours_per_week.quantize(Decimal("0.01"))
        if clean_hours <= ZERO or clean_hours > Decimal("168"):
            raise InvalidPayrollDataError("antall timer per uke for 100 % stilling må være over 0")
        emp.hours_per_week = clean_hours
    if update_occupation_code or occupation_code is not None:
        emp.occupation_code = _validate_occupation_code(occupation_code)
    if salary_type is not None:
        clean_salary_type = salary_type.strip()
        if clean_salary_type not in _VALID_SALARY_TYPES:
            raise InvalidPayrollDataError(f"ugyldig lønnstype «{salary_type}»")
        emp.salary_type = clean_salary_type
        if remuneration_type is None:
            # Keep A-melding avloenningstype synced when caller updates salary_type.
            emp.remuneration_type = clean_salary_type
    if remuneration_type is not None:
        clean_remun = remuneration_type.strip()[:32]
        if not clean_remun:
            raise InvalidPayrollDataError("avlønningstype kan ikke være tom")
        emp.remuneration_type = clean_remun
        if salary_type is None and clean_remun in _VALID_SALARY_TYPES:
            emp.salary_type = clean_remun
    if clear_end_date:
        emp.end_date = None
        emp.end_reason = None
    elif end_date is not None:
        emp.end_date = end_date
        if end_reason is not None:
            emp.end_reason = end_reason.strip()[:64] or None
    elif end_reason is not None:
        emp.end_reason = end_reason.strip()[:64] or None
    if is_primary is not None:
        emp.is_primary = is_primary
    emp.updated_at = utc_now()
    await db.flush()
    return emp


# --- Employee user link (Ansattportal) --------------------------------------------------


async def link_employee_user(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    user_id: int | None,
) -> Employee:
    """Link (or unlink) a company member user to an employee for Ansattportal (/min-lonn/)."""
    # Check company-scoped existence first so sibling/unknown employee_ids always 404
    # before validating user membership.
    if not is_valid_pg_int32(employee_id):
        raise EmployeeNotFoundError("finner ikke den ansatte")
    exists = await db.scalar(
        select(Employee.id).where(Employee.id == employee_id, Employee.company_id == company.id)
    )
    if exists is None:
        raise EmployeeNotFoundError("finner ikke den ansatte")

    # Canonical lock order: CompanyMembership (serializing concurrent links for the
    # same user_id in this company) -> Employee FOR UPDATE.
    if user_id is not None:
        if not is_valid_pg_int32(user_id):
            raise InvalidPayrollDataError(
                "brukeren må være medlem av selskapet før den kan kobles til en ansatt"
            )
        membership = await db.scalar(
            select(CompanyMembership)
            .where(
                CompanyMembership.company_id == company.id,
                CompanyMembership.user_id == user_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if membership is None:
            raise InvalidPayrollDataError(
                "brukeren må være medlem av selskapet før den kan kobles til en ansatt"
            )

    emp = await db.scalar(
        select(Employee)
        .options(selectinload(Employee.employments), selectinload(Employee.tax_cards))
        .where(Employee.id == employee_id, Employee.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if emp is None:
        raise EmployeeNotFoundError("finner ikke den ansatte")

    if user_id is not None:
        other = await db.scalar(
            select(Employee.id)
            .where(
                Employee.company_id == company.id,
                Employee.user_id == user_id,
                Employee.id != emp.id,
            )
            .execution_options(populate_existing=True)
        )
        if other is not None:
            raise PayrollRunConflictError(
                "denne brukerkontoen er allerede koblet til en annen ansatt i selskapet"
            )
    emp.user_id = user_id
    emp.updated_at = utc_now()
    await db.flush()
    return emp
