"""Annual Sammenstillingsoppgave aggregation and PDF orchestration (§ 7-12)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.amelding import sammenstilling_pdf
from myntos.amelding._post_io import is_valid_pg_int32
from myntos.amelding.errors import InvalidAmeldingDataError
from myntos.core.clock import oslo_today
from myntos.core.i18n import pick_language
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.errors import EmployeeNotFoundError
from myntos.domain.lonn.models import (
    Employee,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
    PayrollVariableKind,
)


def _taxable_gross_salary(line: PayrollRunLine) -> Decimal:
    """Return taxable gross salary for ``line``, excluding ``taxable=False`` variable lines."""
    non_taxable_earnings = sum(
        (
            vl.amount
            for vl in line.variable_lines
            if not vl.taxable and vl.kind != PayrollVariableKind.TREKK.value
        ),
        ZERO,
    )
    non_taxable_gross_deductions = sum(
        (
            vl.amount
            for vl in line.variable_lines
            if not vl.taxable
            and vl.kind == PayrollVariableKind.TREKK.value
            and not vl.is_net_deduction
        ),
        ZERO,
    )
    return line.gross_salary - non_taxable_earnings + non_taxable_gross_deductions


@dataclass(frozen=True)
class SammenstillingEmployeeSummary:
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


async def list_sammenstilling(
    db: AsyncSession, *, company: Company, year: int
) -> list[SammenstillingEmployeeSummary]:
    """List every employee with posted payroll in ``year`` and their annual summary."""
    if isinstance(year, bool) or not 2020 <= year <= 2100:
        raise InvalidAmeldingDataError(f"ugyldig år for sammenstillingsoppgave: {year}")

    runs = list(
        await db.scalars(
            select(PayrollRun)
            .options(
                selectinload(PayrollRun.lines).selectinload(PayrollRunLine.employee),
                selectinload(PayrollRun.lines).selectinload(PayrollRunLine.variable_lines),
            )
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == year,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
            )
            .order_by(PayrollRun.month, PayrollRun.id)
        )
    )
    grouped: dict[int, list[tuple[PayrollRun, PayrollRunLine]]] = {}
    for run in runs:
        for ln in run.lines:
            grouped.setdefault(ln.employee_id, []).append((run, ln))

    fp_adjustments = await lonn_service.standing_feriepenger_adjustments_by_employee(
        db, company, year=year
    )
    summaries: list[SammenstillingEmployeeSummary] = []
    for emp_id, items in grouped.items():
        emp = items[0][1].employee
        months = {run.period for run, _ in items}
        adj_fp, _ = fp_adjustments.get(emp_id, (ZERO, ZERO))
        summaries.append(
            SammenstillingEmployeeSummary(
                employee_id=emp_id,
                employee_name=emp.full_name if emp else items[0][1].employee_name,
                employee_number=emp.employee_number if emp else None,
                fnr_masked=emp.fnr_masked if emp else "****** *****",
                total_gross=sum((_taxable_gross_salary(ln) for _, ln in items), ZERO),
                total_holiday_pay_payout=sum((ln.holiday_pay_payout for _, ln in items), ZERO),
                total_vacation_deduction=sum((ln.vacation_deduction for _, ln in items), ZERO),
                total_forskuddstrekk=sum((ln.forskuddstrekk for _, ln in items), ZERO),
                total_feriepenger_basis=sum((ln.feriepenger_basis for _, ln in items), ZERO),
                total_feriepenger_accrued=max(
                    ZERO, sum((ln.feriepenger_accrued for _, ln in items), ZERO) + adj_fp
                ),
                total_otp=sum((ln.otp_amount for _, ln in items), ZERO),
                months_paid=len(months),
            )
        )
    summaries.sort(key=lambda s: (s.employee_name, s.employee_id))
    return summaries


async def render_sammenstilling_for_employee(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    employee_id: int,
    today: date | None = None,
    language: str | None = None,
) -> tuple[bytes, str]:
    """Render annual Sammenstillingsoppgave PDF for one employee (no fnr printed)."""
    if isinstance(year, bool) or not 2020 <= year <= 2100:
        raise InvalidAmeldingDataError(f"ugyldig år for sammenstillingsoppgave: {year}")
    if not is_valid_pg_int32(employee_id):
        raise EmployeeNotFoundError("finner ikke den ansatte")

    lang = pick_language(language)
    emp = await db.scalar(
        select(Employee)
        .options(selectinload(Employee.employments))
        .where(Employee.id == employee_id, Employee.company_id == company.id)
    )
    if emp is None:
        raise EmployeeNotFoundError("finner ikke den ansatte")

    rows = (
        await db.execute(
            select(PayrollRun, PayrollRunLine)
            .join(PayrollRunLine, PayrollRunLine.payroll_run_id == PayrollRun.id)
            .options(selectinload(PayrollRunLine.variable_lines))
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == year,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                PayrollRunLine.employee_id == emp.id,
            )
            .order_by(PayrollRun.month, PayrollRun.id)
        )
    ).all()

    by_period: dict[str, list[PayrollRunLine]] = {}
    all_lines: list[PayrollRunLine] = []
    for run, ln in rows:
        by_period.setdefault(run.period, []).append(ln)
        all_lines.append(ln)

    month_rows = tuple(
        sammenstilling_pdf.SammenstillingMonthRow(
            period=period,
            gross_salary=sum((_taxable_gross_salary(ln) for ln in period_lines), ZERO),
            holiday_pay_payout=sum((ln.holiday_pay_payout for ln in period_lines), ZERO),
            forskuddstrekk=sum((ln.forskuddstrekk for ln in period_lines), ZERO),
            feriepenger_basis=sum((ln.feriepenger_basis for ln in period_lines), ZERO),
        )
        for period, period_lines in sorted(by_period.items())
    )

    year_start = date(year, 1, 1)
    year_end = date(year, 12, 31)
    employments = tuple(
        sammenstilling_pdf.SammenstillingEmploymentRow(
            arbeidsforhold_id=e.arbeidsforhold_id,
            start_date=e.start_date,
            end_date=e.end_date,
            fte_percent=e.fte_percent,
            occupation_code=e.occupation_code,
        )
        for e in emp.employments
        if e.start_date <= year_end and (e.end_date is None or e.end_date >= year_start)
    )

    fp_adjustments = await lonn_service.standing_feriepenger_adjustments_by_employee(
        db, company, year=year
    )
    adj_fp, _ = fp_adjustments.get(emp.id, (ZERO, ZERO))
    addr_parts = [p.strip() for p in (company.address_line, company.postal_code, company.city) if p]
    pdf_bytes = sammenstilling_pdf.render_sammenstilling_pdf(
        sammenstilling_pdf.SammenstillingData(
            year=year,
            generated_on=today or oslo_today(),
            company_name=company.name,
            company_orgnr=company.orgnr,
            company_address=", ".join(addr_parts) if addr_parts else None,
            employee_name=emp.full_name,
            employee_number=emp.employee_number,
            total_gross=sum((_taxable_gross_salary(ln) for ln in all_lines), ZERO),
            total_holiday_pay_payout=sum((ln.holiday_pay_payout for ln in all_lines), ZERO),
            total_vacation_deduction=sum((ln.vacation_deduction for ln in all_lines), ZERO),
            total_forskuddstrekk=sum((ln.forskuddstrekk for ln in all_lines), ZERO),
            total_feriepenger_basis=sum((ln.feriepenger_basis for ln in all_lines), ZERO),
            total_feriepenger_accrued=max(
                ZERO, sum((ln.feriepenger_accrued for ln in all_lines), ZERO) + adj_fp
            ),
            total_otp=sum((ln.otp_amount for ln in all_lines), ZERO),
            total_taxable_benefits=sum((ln.taxable_benefits for ln in all_lines), ZERO),
            total_travel_taxable=sum((ln.travel_taxable for ln in all_lines), ZERO),
            employments=employments,
            months=month_rows,
        ),
        language=lang,
    )
    prefix = "annual-summary" if lang == "en" else "sammenstillingsoppgave"
    return pdf_bytes, f"{prefix}-{year}-{emp.id}.pdf"
