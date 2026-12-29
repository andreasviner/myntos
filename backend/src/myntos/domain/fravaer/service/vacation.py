"""Annual employee vacation balances and statutory/transferred entitlements."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.fravaer.errors import InvalidAbsenceDataError
from myntos.domain.fravaer.models import (
    AbsenceKind,
    AbsenceRecord,
    AbsenceStatus,
    VacationEntitlement,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.lonn.errors import EmployeeNotFoundError
from myntos.domain.lonn.feriepenger import turns_60_in_or_before
from myntos.domain.lonn.models import Employee

from ._common import (
    _INACTIVE_ABSENCE_STATUSES,
    MAX_TRANSFERRED_VACATION_DAYS,
    VacationBalanceView,
    _load_employee,
    count_norwegian_workdays,
    default_statutory_vacation_days,
)


def _vacation_workdays_in_year(record: AbsenceRecord, year: int) -> Decimal:
    """Return the portion of a vacation absence's workdays falling within ``year``."""
    if record.start_date.year == year and record.end_date.year == year:
        return record.workdays
    clamped_start = max(record.start_date, date(year, 1, 1))
    clamped_end = min(record.end_date, date(year, 12, 31))
    if clamped_end < clamped_start:
        return ZERO
    return count_norwegian_workdays(
        clamped_start, clamped_end, degree_percent=record.degree_percent
    )


async def get_vacation_balances(
    db: AsyncSession,
    company: Company,
    year: int,
) -> list[VacationBalanceView]:
    """Compute annual vacation balances per employee for ``company`` and ``year``."""
    if year < 2000 or year > 2150:
        raise InvalidAbsenceDataError("årstall må være mellom 2000 og 2150")

    entitlements = list(
        await db.scalars(
            select(VacationEntitlement).where(
                VacationEntitlement.company_id == company.id,
                VacationEntitlement.year == year,
            )
        )
    )
    ent_by_emp = {e.employee_id: e for e in entitlements}

    year_start = date(year, 1, 1)
    year_end = date(year, 12, 31)
    ferie_rows = list(
        await db.scalars(
            select(AbsenceRecord).where(
                AbsenceRecord.company_id == company.id,
                AbsenceRecord.kind == AbsenceKind.FERIE.value,
                AbsenceRecord.status.notin_(tuple(_INACTIVE_ABSENCE_STATUSES)),
                AbsenceRecord.start_date <= year_end,
                AbsenceRecord.end_date >= year_start,
            )
        )
    )

    used_by_emp: dict[int, Decimal] = {}
    planned_by_emp: dict[int, Decimal] = {}
    referenced_emp_ids = set(ent_by_emp.keys())
    for rec in ferie_rows:
        referenced_emp_ids.add(rec.employee_id)
        days = _vacation_workdays_in_year(rec, year)
        if rec.status == AbsenceStatus.GODKJENT.value:
            used_by_emp[rec.employee_id] = used_by_emp.get(rec.employee_id, ZERO) + days
        else:
            planned_by_emp[rec.employee_id] = planned_by_emp.get(rec.employee_id, ZERO) + days

    employees = list(
        await db.scalars(
            select(Employee)
            .where(Employee.company_id == company.id)
            .order_by(Employee.full_name.asc(), Employee.id.asc())
        )
    )

    results: list[VacationBalanceView] = []
    for emp in employees:
        if not emp.is_active and emp.id not in referenced_emp_ids:
            continue
        is_60_plus = turns_60_in_or_before(emp.birth_date, year)
        ent = ent_by_emp.get(emp.id)
        statutory = (
            ent.statutory_days
            if ent is not None
            else default_statutory_vacation_days(emp.birth_date, year)
        )
        transferred = ent.transferred_days if ent is not None else 0
        extra = ent.extra_days if ent is not None else 0
        entitled = statutory + extra
        total_avail = Decimal(entitled + transferred).quantize(Decimal("0.01"))
        used = used_by_emp.get(emp.id, ZERO).quantize(Decimal("0.01"))
        planned = planned_by_emp.get(emp.id, ZERO).quantize(Decimal("0.01"))
        remaining = (total_avail - used - planned).quantize(Decimal("0.01"))

        results.append(
            VacationBalanceView(
                employee_id=emp.id,
                employee_name=emp.full_name,
                employee_number=emp.employee_number,
                fnr_masked=emp.fnr_masked,
                birth_date=emp.birth_date,
                is_age_60_plus=is_60_plus,
                year=year,
                statutory_days=statutory,
                extra_days=extra,
                entitled_days=entitled,
                transferred_days=transferred,
                total_available_days=total_avail,
                used_days=used,
                planned_days=planned,
                remaining_days=remaining,
                has_custom_entitlement=ent is not None,
            )
        )
    return results


async def upsert_vacation_entitlement(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    year: int,
    statutory_days: int | None = None,
    transferred_days: int = 0,
    extra_days: int = 0,
    user_id: int | None = None,
) -> VacationBalanceView:
    """Create or update an employee's annual vacation entitlement and carryover."""
    if year < 2000 or year > 2150:
        raise InvalidAbsenceDataError("årstall må være mellom 2000 og 2150")
    emp = await _load_employee(db, company, employee_id)

    resolved_statutory = (
        statutory_days
        if statutory_days is not None
        else default_statutory_vacation_days(emp.birth_date, year)
    )
    if resolved_statutory < 0 or resolved_statutory > 60:
        raise InvalidAbsenceDataError("lovfestede feriedager må være mellom 0 og 60")
    if transferred_days < 0 or transferred_days > MAX_TRANSFERRED_VACATION_DAYS:
        raise InvalidAbsenceDataError(
            f"overførte feriedager må være mellom 0 og {MAX_TRANSFERRED_VACATION_DAYS} "
            "(ferieloven § 7)"
        )
    if extra_days < 0 or extra_days > 60:
        raise InvalidAbsenceDataError("ekstra avtalte feriedager må være mellom 0 og 60")

    # Serialize concurrent upserts per employee and recover cleanly if two
    # requests race to insert the same (employee_id, year) entitlement row.
    await db.execute(
        select(Employee.id)
        .where(Employee.id == emp.id, Employee.company_id == company.id)
        .with_for_update()
    )
    row = await db.scalar(
        select(VacationEntitlement)
        .where(
            VacationEntitlement.company_id == company.id,
            VacationEntitlement.employee_id == emp.id,
            VacationEntitlement.year == year,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    now = utc_now()
    if row is None:
        candidate = VacationEntitlement(
            company_id=company.id,
            employee_id=emp.id,
            year=year,
            statutory_days=resolved_statutory,
            transferred_days=transferred_days,
            extra_days=extra_days,
            updated_at=now,
            updated_by_user_id=user_id,
        )
        try:
            async with db.begin_nested():
                db.add(candidate)
                await db.flush()
        except IntegrityError:
            row = await db.scalar(
                select(VacationEntitlement)
                .where(
                    VacationEntitlement.company_id == company.id,
                    VacationEntitlement.employee_id == emp.id,
                    VacationEntitlement.year == year,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if row is None:  # pragma: no cover - defensive
                raise
            row.statutory_days = resolved_statutory
            row.transferred_days = transferred_days
            row.extra_days = extra_days
            row.updated_at = now
            row.updated_by_user_id = user_id
            await db.flush()
    else:
        row.statutory_days = resolved_statutory
        row.transferred_days = transferred_days
        row.extra_days = extra_days
        row.updated_at = now
        row.updated_by_user_id = user_id
        await db.flush()

    balances = await get_vacation_balances(db, company, year)
    for item in balances:
        if item.employee_id == emp.id:
            return item
    raise EmployeeNotFoundError("finner ikke feriesaldo for den ansatte")
