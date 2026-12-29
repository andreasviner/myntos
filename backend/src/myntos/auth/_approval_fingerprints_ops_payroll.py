"""TOCTOU snapshotters for payroll, timesheet-transfer, holiday-pay, and inventory routes.

Companion module to :mod:`myntos.auth._approval_fingerprints_ops` keeping every
auth snapshot module concise and well below the file-size cap. Covers:

- ``payroll_run_id`` (:func:`snap_payroll_run` covering full totals, accruals,
  holiday-pay earning-year split, variable/benefit/deduction rows, and linked
  travel claims)
- ``POST .../timer/timelister/perioder/{period_id}/overfor-lonn`` (time settings,
  employments, computed payroll variable lines, and target draft payroll run)
- ``POST .../lager/varetelling`` (warehouse, item settings, movements up to
  ``counted_on``, product costs, and live ``1460`` ledger/inventory balances)
- ``POST .../lonn/feriepenger-justering`` (previewed YTD feriepenger/AGA deltas,
  effective rates, and voucher lines)
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import parse_qs

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.amelding.models import AmeldingSubmission
from myntos.domain.fravaer.models import AbsenceRecord
from myntos.domain.fravaer.service.absences import _sick_spell_first_day
from myntos.domain.fravaer.service.inntektsmelding_drafts import compute_three_month_income
from myntos.domain.lager.models import StockItemSettings, StockMovement, Warehouse
from myntos.domain.lager.service import stocktake as lager_stocktake
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.errors import InvalidPayrollDataError
from myntos.domain.lonn.models import Employee, PayrollRun, PayrollRunStatus, PayrollSettings
from myntos.domain.lonn.service import feriepenger as lonn_feriepenger
from myntos.domain.lonn.service import preview as lonn_preview
from myntos.domain.produkter.models import Product
from myntos.domain.reise.models import TravelClaim
from myntos.domain.timer import service as timer_service
from myntos.domain.timer.models import TimeEntry
from myntos.domain.timer.timelister._common import _summarize_entries
from myntos.domain.timer.timelister.payroll_transfer import (
    _build_payroll_variable_lines,
    _posted_base_salary_employee_ids,
)
from myntos.domain.timer.timelister.periods import get_timesheet_period
from myntos.domain.timer.timelister.settings import get_employee_time_settings

CoerceIntFn = Callable[[Any], int | None]
CoerceBoolFn = Callable[[Any], bool | None]
JsonSafeFn = Callable[[Any], Any]

_DATE_ADAPTER: TypeAdapter[date] = TypeAdapter(date)
_OVERFOR_LONN_RE = re.compile(r"/timer/timelister/perioder/([^/]+)/overfor-lonn$")


def opt_str(value: Any) -> str | None:
    """Convert optional scalar/Decimal/date values to canonical string or ``None``."""
    if value is None:
        return None
    return str(value)


_str = opt_str


def parse_body_date(raw: Any) -> date | None:
    """Parse a JSON date field identically to Pydantic v2 ``date`` validation.

    Strips leading/trailing whitespace on string values (matching routes that
    accept ``date | str`` and strip via ``lonn_helpers._parse_optional_date``)
    and accepts ISO dates, ISO datetimes, and Unix timestamps so body
    snapshotters never diverge from FastAPI request schemas.
    """
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, str):
        raw = raw.strip()
        if not raw:
            return None
    try:
        return _DATE_ADAPTER.validate_python(raw)
    except (ValidationError, ValueError, TypeError):
        return None


def parse_body_decimal(raw: Any) -> Decimal | None:
    """Parse an optional ISO or Norwegian-formatted decimal matching ``lonn_helpers``."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        try:
            val = Decimal(str(raw))
        except InvalidOperation:
            return None
        return val if val.is_finite() else None
    if not isinstance(raw, (Decimal, str)):
        return None
    if isinstance(raw, str) and not raw.strip():
        return None
    from myntos.api.v1.lonn_helpers import _parse_employment_decimal

    try:
        return _parse_employment_decimal(raw, error_message="ugyldig desimaltall")
    except InvalidPayrollDataError:
        return None


async def snap_payroll_run(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    """Snapshot every payroll run total, line accrual, variable/benefit/deduction row, and claim."""
    run = await lonn_service.get_payroll_run(db, company, pk)
    travel_claim_ids = sorted(
        int(cid)
        for cid in await db.scalars(
            select(TravelClaim.id).where(
                TravelClaim.company_id == company.id,
                TravelClaim.payroll_run_id == run.id,
            )
        )
    )
    return {
        "kind": "payroll_run",
        "id": run.id,
        "year": run.year,
        "month": run.month,
        "period": run.period,
        "payday": _str(run.payday),
        "status": run.status,
        "is_june_settlement": bool(run.is_june_settlement),
        "halv_skatt": bool(run.halv_skatt),
        "aga_zone": run.aga_zone,
        "aga_beregningsregel": run.aga_beregningsregel,
        "aga_rate": _str(run.aga_rate),
        "otp_rate": _str(run.otp_rate),
        "total_gross": _str(run.total_gross),
        "total_holiday_pay_payout": _str(run.total_holiday_pay_payout),
        "total_vacation_deduction": _str(run.total_vacation_deduction),
        "total_forskuddstrekk": _str(run.total_forskuddstrekk),
        "total_net": _str(run.total_net),
        "total_aga": _str(run.total_aga),
        "total_feriepenger_accrued": _str(run.total_feriepenger_accrued),
        "total_aga_feriepenger_accrued": _str(run.total_aga_feriepenger_accrued),
        "total_otp": _str(run.total_otp),
        "total_travel_tax_free": _str(run.total_travel_tax_free),
        "total_travel_taxable": _str(run.total_travel_taxable),
        "total_net_deduction": _str(run.total_net_deduction),
        "total_taxable_benefits": _str(run.total_taxable_benefits),
        "total_garnishment_deduction": _str(run.total_garnishment_deduction),
        "transaction_pk": run.transaction_pk,
        "reversal_transaction_pk": run.reversal_transaction_pk,
        "travel_claim_ids": travel_claim_ids,
        "lines": [
            {
                "id": line.id,
                "employee_id": line.employee_id,
                "employment_id": line.employment_id,
                "employee_name": line.employee_name,
                "skattekort_type": line.skattekort_type,
                "skattekort_tabell": line.skattekort_tabell,
                "skattekort_prosent": _str(line.skattekort_prosent),
                "base_salary": _str(line.base_salary),
                "bonus": _str(line.bonus),
                "other_taxable": _str(line.other_taxable),
                "vacation_deduction": _str(line.vacation_deduction),
                "holiday_pay_payout": _str(line.holiday_pay_payout),
                "holiday_pay_prior_year_part": _str(line.holiday_pay_prior_year_part),
                "holiday_pay_same_year_part": _str(line.holiday_pay_same_year_part),
                "gross_salary": _str(line.gross_salary),
                "forskuddstrekk": _str(line.forskuddstrekk),
                "extra_forskuddstrekk": _str(line.extra_forskuddstrekk),
                "extra_tax_override_amount": _str(line.extra_tax_override_amount),
                "extra_tax_override_min_percent": _str(line.extra_tax_override_min_percent),
                "target_forskuddstrekk_override": _str(line.target_forskuddstrekk_override),
                "net_pay": _str(line.net_pay),
                "feriepenger_basis": _str(line.feriepenger_basis),
                "feriepenger_rate": _str(line.feriepenger_rate),
                "feriepenger_accrued": _str(line.feriepenger_accrued),
                "aga_basis": _str(line.aga_basis),
                "aga_amount": _str(line.aga_amount),
                "aga_feriepenger_accrued": _str(line.aga_feriepenger_accrued),
                "otp_basis": _str(line.otp_basis),
                "otp_amount": _str(line.otp_amount),
                "travel_tax_free": _str(line.travel_tax_free),
                "travel_taxable": _str(line.travel_taxable),
                "net_deduction": _str(line.net_deduction),
                "taxable_benefits": _str(line.taxable_benefits),
                "garnishment_deduction": _str(line.garnishment_deduction),
                "variable_lines": [
                    {
                        "id": vl.id,
                        "pay_code_id": vl.pay_code_id,
                        "kind": vl.kind,
                        "description": vl.description,
                        "hours": _str(vl.hours),
                        "rate": _str(vl.rate),
                        "amount": _str(vl.amount),
                        "gl_account": vl.gl_account,
                        "aga_liable": bool(vl.aga_liable),
                        "taxable": bool(vl.taxable),
                        "amelding_beskrivelse": vl.amelding_beskrivelse,
                        "feriepenger_eligible": bool(vl.feriepenger_eligible),
                        "is_net_deduction": bool(vl.is_net_deduction),
                    }
                    for vl in line.variable_lines
                ],
                "benefit_lines": [
                    {
                        "id": bl.id,
                        "benefit_id": bl.benefit_id,
                        "benefit_kind": bl.benefit_kind,
                        "description": bl.description,
                        "gl_account": bl.gl_account,
                        "taxable_value": _str(bl.taxable_value),
                    }
                    for bl in line.benefit_lines
                ],
                "deduction_lines": [
                    {
                        "id": dl.id,
                        "deduction_id": dl.deduction_id,
                        "deduction_kind": dl.deduction_kind,
                        "creditor_name": dl.creditor_name,
                        "gl_account": dl.gl_account,
                        "amount": _str(dl.amount),
                    }
                    for dl in line.deduction_lines
                ],
            }
            for line in run.lines
        ],
    }


async def snap_timesheet_payroll_transfer(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    parsed: dict[str, Any],
    *,
    coerce_int: CoerceIntFn,
    coerce_positive_int: CoerceIntFn,
    coerce_bool: CoerceBoolFn,
    json_safe: JsonSafeFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot rates, employments, computed NOK lines, target run, and live payroll preview."""
    match = _OVERFOR_LONN_RE.search(normalized_path)
    if match is None:
        return []
    period_id = coerce_positive_int(match.group(1))
    if period_id is None:
        return []

    try:
        period = await get_timesheet_period(db, company=company, period_id=period_id)
    except Exception as exc:
        if not (isinstance(exc, LookupError) or is_handled_error(exc)):
            raise
        return [{"kind": "timesheet_payroll_transfer", "period_id": period_id, "missing": True}]

    payroll_run_id = coerce_positive_int(parsed.get("payroll_run_id"))
    req_year = coerce_int(parsed.get("year"))
    req_month = coerce_int(parsed.get("month"))
    include_normal_hours = coerce_bool(parsed.get("include_normal_hours"))

    settings_snap: dict[str, Any] | None = None
    employments_snap: list[dict[str, Any]] = []
    computed_lines: list[dict[str, Any]] | None = None
    var_lines: list[lonn_service.VariableLineInput] = []
    computed_error = False

    if period.employee_id is not None and period.employee is not None:
        employee = period.employee
        settings_view = await get_employee_time_settings(
            db, company=company, employee_id=employee.id
        )
        settings_snap = {
            "employee_id": settings_view.employee_id,
            "normal_hours_per_week": _str(settings_view.normal_hours_per_week),
            "internal_cost_rate": _str(settings_view.internal_cost_rate),
            "overtime_50_rate": _str(settings_view.overtime_50_rate),
            "overtime_100_rate": _str(settings_view.overtime_100_rate),
            "hourly_wage_rate": _str(settings_view.hourly_wage_rate),
            "flexitime_opening_hours": _str(settings_view.flexitime_opening_hours),
            "is_persisted": bool(settings_view.is_persisted),
        }
        employments_snap = [
            {
                "id": emp.id,
                "salary_type": emp.salary_type,
                "monthly_salary": _str(emp.monthly_salary),
                "hours_per_week": _str(emp.hours_per_week),
                "fte_percent": _str(emp.fte_percent),
                "is_primary": bool(emp.is_primary),
                "start_date": _str(emp.start_date),
                "end_date": _str(emp.end_date),
            }
            for emp in sorted(employee.employments, key=lambda item: item.id)
        ]
        entries = list(
            await db.scalars(
                select(TimeEntry)
                .where(
                    TimeEntry.company_id == company.id,
                    TimeEntry.employee_id == employee.id,
                    TimeEntry.worked_on >= period.period_start,
                    TimeEntry.worked_on <= period.period_end,
                )
                .order_by(TimeEntry.worked_on.asc(), TimeEntry.id.asc())
            )
        )
        breakdown = _summarize_entries(entries)
        try:
            var_lines = _build_payroll_variable_lines(
                period=period,
                employee=employee,
                settings=settings_view,
                breakdown=breakdown,
                include_normal_hours=include_normal_hours,
            )
            computed_lines = [
                {
                    "kind": vl.kind,
                    "hours": _str(vl.hours),
                    "rate": _str(vl.rate),
                    "amount": _str(vl.amount),
                }
                for vl in var_lines
            ]
        except Exception as exc:
            if not is_handled_error(exc):
                raise
            computed_error = True

    target_run_snap: dict[str, Any] | None = None
    target_run_obj: PayrollRun | None = None
    target_year: int | None = None
    target_month: int | None = None
    has_posted_month: bool | None = None
    paid_base_ids: list[int] = []

    if payroll_run_id is not None:
        try:
            target_run_obj = await lonn_service.get_payroll_run(db, company, payroll_run_id)
            target_run_snap = await snap_payroll_run(db, company, normalized_path, payroll_run_id)
            target_year = target_run_obj.year
            target_month = target_run_obj.month
            paid_base_ids = sorted(
                await _posted_base_salary_employee_ids(
                    db, company=company, year=target_year, month=target_month
                )
            )
        except Exception as exc:
            if not (isinstance(exc, LookupError) or is_handled_error(exc)):
                raise
            target_run_snap = {"kind": "payroll_run", "id": payroll_run_id, "missing": True}
    else:
        target_year = req_year if req_year is not None else period.period_end.year
        target_month = req_month if req_month is not None else period.period_end.month
        existing_draft_id = await db.scalar(
            select(PayrollRun.id)
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == target_year,
                PayrollRun.month == target_month,
                PayrollRun.status == PayrollRunStatus.UTKAST.value,
            )
            .order_by(PayrollRun.id.desc())
            .limit(1)
        )
        if existing_draft_id is not None:
            target_run_obj = await lonn_service.get_payroll_run(db, company, int(existing_draft_id))
            target_run_snap = await snap_payroll_run(
                db, company, normalized_path, int(existing_draft_id)
            )
        has_posted_month = bool(
            await db.scalar(
                select(PayrollRun.id)
                .where(
                    PayrollRun.company_id == company.id,
                    PayrollRun.year == target_year,
                    PayrollRun.month == target_month,
                    PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                )
                .limit(1)
            )
        )
        paid_base_ids = sorted(
            await _posted_base_salary_employee_ids(
                db, company=company, year=target_year, month=target_month
            )
        )

    # Snapshot the full resulting company-wide payroll preview so post-hold
    # edits to PayrollSettings, any active employee's skattekort/salary/rate,
    # EmployeeBenefit, EmployeeDeduction, or CustomPayCode trigger drift.
    payroll_preview_snap: Any = None
    if target_year is not None and target_month is not None and var_lines:
        try:
            if (
                target_run_obj is not None
                and target_run_obj.status == PayrollRunStatus.UTKAST.value
            ):
                all_vars: list[lonn_service.VariableLineInput] = []
                overrides: list[lonn_service.LineOverrideInput] = []
                existing_emp_ids: set[int] = set()
                for ln in target_run_obj.lines:
                    existing_emp_ids.add(ln.employee_id)
                    if target_run_obj.is_june_settlement or ln.holiday_pay_payout > ZERO:
                        existing_hp: Decimal | None = ln.holiday_pay_payout
                        existing_hp_prior: Decimal | None = ln.holiday_pay_prior_year_part
                        existing_hp_same: Decimal | None = ln.holiday_pay_same_year_part
                    else:
                        existing_hp = None
                        existing_hp_prior = None
                        existing_hp_same = None
                    overrides.append(
                        lonn_service.LineOverrideInput(
                            employee_id=ln.employee_id,
                            base_salary=ln.base_salary,
                            bonus=ln.bonus,
                            other_taxable=ln.other_taxable,
                            vacation_deduction=ln.vacation_deduction,
                            holiday_pay_payout=existing_hp,
                            holiday_pay_prior_year_part=existing_hp_prior,
                            holiday_pay_same_year_part=existing_hp_same,
                            extra_tax_amount=ln.extra_tax_override_amount,
                            extra_tax_min_percent=ln.extra_tax_override_min_percent,
                            target_forskuddstrekk=ln.target_forskuddstrekk_override,
                        )
                    )
                    for vl in ln.variable_lines:
                        uses_hr = vl.hours is not None and vl.rate is not None
                        all_vars.append(
                            lonn_service.VariableLineInput(
                                employee_id=vl.employee_id,
                                kind=vl.kind,
                                description=vl.description,
                                hours=vl.hours if uses_hr else None,
                                rate=vl.rate if uses_hr else None,
                                amount=None if uses_hr else vl.amount,
                                feriepenger_eligible=vl.feriepenger_eligible,
                                is_net_deduction=vl.is_net_deduction,
                                pay_code_id=vl.pay_code_id,
                                gl_account=vl.gl_account,
                                aga_liable=vl.aga_liable,
                                taxable=vl.taxable,
                                amelding_beskrivelse=vl.amelding_beskrivelse,
                            )
                        )
                all_vars.extend(var_lines)
                for eid in sorted(set(paid_base_ids) - existing_emp_ids):
                    overrides.append(
                        lonn_service.LineOverrideInput(employee_id=eid, base_salary=ZERO)
                    )
                existing_claim_ids = sorted(
                    int(cid)
                    for cid in await db.scalars(
                        select(TravelClaim.id).where(
                            TravelClaim.company_id == company.id,
                            TravelClaim.payroll_run_id == target_run_obj.id,
                        )
                    )
                )
                preview_obj, _ = await lonn_preview._compute_payroll_preview(
                    db,
                    company=company,
                    year=target_run_obj.year,
                    month=target_run_obj.month,
                    payday=target_run_obj.payday,
                    is_june_settlement=target_run_obj.is_june_settlement,
                    halv_skatt=target_run_obj.halv_skatt,
                    overrides=overrides,
                    variable_lines=all_vars,
                    travel_claim_ids=existing_claim_ids,
                    allow_run_id=target_run_obj.id,
                )
            else:
                supp_overrides = [
                    lonn_service.LineOverrideInput(employee_id=eid, base_salary=ZERO)
                    for eid in paid_base_ids
                ]
                preview_obj, _ = await lonn_preview._compute_payroll_preview(
                    db,
                    company=company,
                    year=target_year,
                    month=target_month,
                    overrides=supp_overrides,
                    variable_lines=var_lines,
                )
            payroll_preview_snap = json_safe(preview_obj)
        except Exception as exc:
            if not (isinstance(exc, LookupError) or is_handled_error(exc)):
                raise
            payroll_preview_snap = {"error": type(exc).__name__}

    return [
        {
            "kind": "timesheet_payroll_transfer",
            "period_id": period.id,
            "period_status": period.status,
            "period_payroll_run_id": period.payroll_run_id,
            "employee_time_settings": settings_snap,
            "employments": employments_snap,
            "computed_lines": computed_lines,
            "computed_error": computed_error,
            "target_year": target_year,
            "target_month": target_month,
            "has_posted_month": has_posted_month,
            "paid_base_employee_ids": paid_base_ids,
            "target_payroll_run": target_run_snap,
            "payroll_preview": payroll_preview_snap,
        }
    ]


async def snap_lager_varetelling(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    coerce_positive_int: CoerceIntFn,
) -> list[dict[str, Any]]:
    """Snapshot warehouse, item settings, movements through ``counted_on``, costs, and 1460."""
    warehouse_id = coerce_positive_int(parsed.get("warehouse_id"))
    counted_on = parse_body_date(parsed.get("counted_on"))
    if warehouse_id is None or counted_on is None:
        return [
            {
                "kind": "lager_varetelling",
                "invalid_payload": True,
                "raw_warehouse_id": _str(parsed.get("warehouse_id")),
                "raw_counted_on": _str(parsed.get("counted_on")),
            }
        ]

    warehouse = await db.scalar(
        select(Warehouse).where(Warehouse.id == warehouse_id, Warehouse.company_id == company.id)
    )
    warehouse_snap: dict[str, Any] = (
        {
            "id": warehouse.id,
            "code": warehouse.code,
            "name": warehouse.name,
            "active": bool(warehouse.active),
        }
        if warehouse is not None
        else {"id": warehouse_id, "missing": True}
    )

    raw_items = parsed.get("items")
    product_ids: list[int] = []
    if isinstance(raw_items, list):
        seen: set[int] = set()
        for item in raw_items:
            if isinstance(item, dict):
                pid = coerce_positive_int(item.get("product_id"))
                if pid is not None and pid not in seen:
                    seen.add(pid)
                    product_ids.append(pid)
    product_ids.sort()

    products_by_id: dict[int, Product] = {}
    settings_by_prod: dict[int, StockItemSettings] = {}
    movements: list[StockMovement] = []
    if product_ids:
        products_by_id = {
            p.id: p
            for p in await db.scalars(
                select(Product).where(Product.company_id == company.id, Product.id.in_(product_ids))
            )
        }
        settings_by_prod = {
            s.product_id: s
            for s in await db.scalars(
                select(StockItemSettings).where(
                    StockItemSettings.company_id == company.id,
                    StockItemSettings.product_id.in_(product_ids),
                )
            )
        }
        movements = list(
            await db.scalars(
                select(StockMovement)
                .where(
                    StockMovement.company_id == company.id,
                    StockMovement.warehouse_id == warehouse_id,
                    StockMovement.product_id.in_(product_ids),
                    StockMovement.moved_on <= counted_on,
                )
                .order_by(StockMovement.moved_on.asc(), StockMovement.id.asc())
            )
        )

    current_1460 = await lager_stocktake._ledger_inventory_balance_as_of(
        db, company=company, as_of=counted_on
    )
    company_inv_value = await lager_stocktake._company_inventory_value_as_of(
        db, company=company, as_of=counted_on
    )

    return [
        {
            "kind": "lager_varetelling",
            "counted_on": _str(counted_on),
            "warehouse": warehouse_snap,
            "products": [
                (
                    {
                        "id": p.id,
                        "product_number": p.product_number,
                        "name": p.name,
                        "cost_price": _str(p.cost_price),
                        "unit": p.unit,
                    }
                    if (p := products_by_id.get(pid)) is not None
                    else {"id": pid, "missing": True}
                )
                for pid in product_ids
            ],
            "item_settings": [
                {
                    "product_id": pid,
                    "track_stock": bool(s.track_stock),
                    "valuation_method": s.valuation_method,
                }
                for pid in product_ids
                if (s := settings_by_prod.get(pid)) is not None
            ],
            "movements": [
                {
                    "id": mov.id,
                    "product_id": mov.product_id,
                    "movement_kind": mov.movement_kind,
                    "quantity_delta": _str(mov.quantity_delta),
                    "unit_cost": _str(mov.unit_cost),
                    "moved_on": _str(mov.moved_on),
                }
                for mov in movements
            ],
            "current_1460_balance": _str(current_1460),
            "company_inventory_value_as_of": _str(company_inv_value),
        }
    ]


async def snap_feriepenger_adjustment(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    coerce_int: CoerceIntFn,
    coerce_positive_int: CoerceIntFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot computed YTD feriepenger/AGA adjustment deltas, rates, and voucher lines."""
    year = coerce_int(parsed.get("year"))
    if year is None:
        return [
            {
                "kind": "feriepenger_adjustment",
                "invalid_payload": True,
                "raw_year": _str(parsed.get("year")),
            }
        ]

    raw_entry_date = parsed.get("entry_date")
    entry_date: date | None = None
    if raw_entry_date is not None and not (
        isinstance(raw_entry_date, str) and not raw_entry_date.strip()
    ):
        entry_date = parse_body_date(raw_entry_date)
        if entry_date is None:
            return [
                {
                    "kind": "feriepenger_adjustment",
                    "invalid_payload": True,
                    "year": year,
                    "raw_entry_date": _str(raw_entry_date),
                }
            ]

    raw_target_rate = parsed.get("target_rate")
    target_rate: Decimal | None = None
    if raw_target_rate is not None and not (
        isinstance(raw_target_rate, str) and not raw_target_rate.strip()
    ):
        target_rate = parse_body_decimal(raw_target_rate)
        if target_rate is None:
            return [
                {
                    "kind": "feriepenger_adjustment",
                    "invalid_payload": True,
                    "year": year,
                    "raw_target_rate": _str(raw_target_rate),
                }
            ]

    raw_emp_ids = parsed.get("employee_ids")
    employee_ids: list[int] | None = None
    if isinstance(raw_emp_ids, list):
        employee_ids = [cid for raw in raw_emp_ids if (cid := coerce_positive_int(raw)) is not None]

    try:
        prev = await lonn_feriepenger.preview_feriepenger_adjustment(
            db,
            company=company,
            year=year,
            entry_date=entry_date,
            target_rate=target_rate,
            employee_ids=employee_ids,
        )
    except Exception as exc:
        if not (isinstance(exc, LookupError) or is_handled_error(exc)):
            raise
        return [{"kind": "feriepenger_adjustment", "year": year, "error": True}]

    return [
        {
            "kind": "feriepenger_adjustment",
            "year": prev.year,
            "entry_date": _str(prev.entry_date),
            "aga_zone": prev.aga_zone,
            "aga_beregningsregel": prev.aga_beregningsregel,
            "aga_rate": _str(prev.aga_rate),
            "default_feriepenger_rate": _str(prev.default_feriepenger_rate),
            "target_rate": _str(prev.target_rate),
            "total_basis_ytd": _str(prev.total_basis_ytd),
            "total_booked_feriepenger": _str(prev.total_booked_feriepenger),
            "total_booked_aga_feriepenger": _str(prev.total_booked_aga_feriepenger),
            "total_target_feriepenger": _str(prev.total_target_feriepenger),
            "total_target_aga_feriepenger": _str(prev.total_target_aga_feriepenger),
            "total_feriepenger_delta": _str(prev.total_feriepenger_delta),
            "total_aga_feriepenger_delta": _str(prev.total_aga_feriepenger_delta),
            "can_post": bool(prev.can_post),
            "lines": [
                {
                    "employee_id": ln.employee_id,
                    "feriepenger_basis_ytd": _str(ln.feriepenger_basis_ytd),
                    "booked_feriepenger": _str(ln.booked_feriepenger),
                    "booked_aga_feriepenger": _str(ln.booked_aga_feriepenger),
                    "effective_rate": _str(ln.effective_rate),
                    "target_feriepenger": _str(ln.target_feriepenger),
                    "target_aga_feriepenger": _str(ln.target_aga_feriepenger),
                    "feriepenger_delta": _str(ln.feriepenger_delta),
                    "aga_feriepenger_delta": _str(ln.aga_feriepenger_delta),
                    "already_paid_next_year": _str(ln.already_paid_next_year),
                }
                for ln in prev.lines
            ],
            "voucher_lines": [
                {
                    "account_number": vl.account_number,
                    "debit": _str(vl.debit),
                    "credit": _str(vl.credit),
                }
                for vl in prev.voucher_lines
            ],
            "previous_adjustments": [
                {
                    "transaction_pk": item.transaction_pk,
                    "is_reversed": bool(item.is_reversed),
                }
                for item in prev.previous_adjustments
            ],
        }
    ]


async def snap_absence_live(
    db: AsyncSession,
    company: Company,
    path: str,
    pk: int,
    *,
    missing_error_cls: type[Exception],
) -> dict[str, Any]:
    """Snapshot ``AbsenceRecord`` plus live 3-month salary & AGA inputs for ``/nav-refusjon``."""
    row = await db.scalar(
        select(AbsenceRecord).where(AbsenceRecord.id == pk, AbsenceRecord.company_id == company.id)
    )
    if row is None:
        raise missing_error_cls("finner ikke fraværsregistreringen")
    snap: dict[str, Any] = {
        "kind": "absence_record",
        "id": row.id,
        "employee_id": row.employee_id,
        "absence_kind": row.kind,
        "status": row.status,
        "start_date": _str(row.start_date),
        "end_date": _str(row.end_date),
        "workdays": _str(row.workdays),
        "degree_percent": _str(row.degree_percent),
        "employer_period_days": row.employer_period_days,
        "nav_period_days": row.nav_period_days,
        "nav_refund_claim_id": row.nav_refund_claim_id,
    }
    if path.rstrip("/").endswith("/nav-refusjon"):
        settings_row = await db.scalar(
            select(PayrollSettings).where(PayrollSettings.company_id == company.id)
        )
        emp = await db.scalar(
            select(Employee)
            .options(selectinload(Employee.employments))
            .where(Employee.id == row.employee_id, Employee.company_id == company.id)
        )
        first_day = await _sick_spell_first_day(db, company, row)
        monthly_income: str | None = None
        if emp is not None:
            income_res = await compute_three_month_income(db, company, emp, first_day)
            monthly_income = _str(income_res.monthly_income)
        snap["nav_refund_inputs"] = {
            "first_absence_day": _str(first_day),
            "monthly_income": monthly_income,
            "aga_zone": settings_row.aga_zone if settings_row is not None else "1",
            "aga_beregningsregel": (
                settings_row.aga_beregningsregel
                if settings_row is not None
                else "generelleNaeringer"
            ),
        }
    return snap


async def snap_nav_lps_sync(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    parsed: dict[str, Any],
) -> list[dict[str, Any]]:
    """Snapshot ``company.orgnr`` and ``PayrollSettings.underenhet_orgnr`` for NAV LPS pulls."""
    underenhet_raw = await db.scalar(
        select(PayrollSettings.underenhet_orgnr).where(PayrollSettings.company_id == company.id)
    )
    underenhet = (underenhet_raw or "").strip() or None
    is_forespoersler = normalized_path.endswith("/fravaer/nav/forespoersler/hent")
    raw_families = parsed.get("api_families")
    families = (
        sorted({str(f).strip().lower() for f in raw_families if str(f).strip()})
        if isinstance(raw_families, list)
        else None
    )
    return [
        {
            "kind": "nav_forespoersler_sync" if is_forespoersler else "nav_sykmeldinger_sync",
            "company_orgnr": company.orgnr,
            "underenhet_orgnr": underenhet,
            "effective_underenhet_orgnr": underenhet or company.orgnr,
            "api_families": families if is_forespoersler else None,
            "fom": _str(parsed.get("fom")),
            "tom": _str(parsed.get("tom")),
        }
    ]


async def snap_amelding_a07_fetch(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    parsed: dict[str, Any],
    *,
    query: str | None = None,
    file_sha256: str | None = None,
    coerce_int: CoerceIntFn,
    coerce_bool: CoerceBoolFn,
) -> list[dict[str, Any]]:
    """Snapshot existing A-melding submissions, payroll settings, and staff for A07 imports."""
    is_file = normalized_path.endswith("/amelding/import-a07/fil")
    src: dict[str, Any] = parsed
    if is_file:
        qs = parse_qs(query or "", keep_blank_values=True)
        src = {k: vals[-1] for k, vals in qs.items() if vals}

    year = coerce_int(src.get("year"))
    m_from = coerce_int(src.get("month_from"))
    m_to = coerce_int(src.get("month_to"))
    eff_from = 1 if m_from is None else m_from
    eff_to = 12 if m_to is None else m_to

    if normalized_path.endswith("/amelding/avstemming/hent"):
        subs = (
            list(
                await db.scalars(
                    select(AmeldingSubmission)
                    .where(
                        AmeldingSubmission.company_id == company.id,
                        AmeldingSubmission.year == year,
                        AmeldingSubmission.month >= eff_from,
                        AmeldingSubmission.month <= eff_to,
                    )
                    .order_by(AmeldingSubmission.id.asc())
                )
            )
            if year is not None
            else []
        )
        return [
            {
                "kind": "amelding_a07_reconciliation_fetch",
                "company_orgnr": company.orgnr,
                "year": year,
                "month_from": eff_from,
                "month_to": eff_to,
                "submissions": [
                    {
                        "id": s.id,
                        "month": s.month,
                        "status": s.status,
                        "is_replacement": bool(s.is_replacement),
                        "forsendelses_id": s.forsendelses_id,
                    }
                    for s in subs
                ],
            }
        ]

    raw_dry = src.get("dry_run")
    is_dry = True if raw_dry is None else bool(coerce_bool(raw_dry))
    raw_save = src.get("save_reconciliation")
    save_rec = True if raw_save is None else bool(coerce_bool(raw_save))
    ps = await db.scalar(select(PayrollSettings).where(PayrollSettings.company_id == company.id))
    emps = list(
        await db.scalars(
            select(Employee)
            .where(Employee.company_id == company.id)
            .options(selectinload(Employee.employments))
            .order_by(Employee.id.asc())
        )
    )
    snap: dict[str, Any] = {
        "kind": "amelding_a07_import_file" if is_file else "amelding_a07_import_fetch",
        "company_orgnr": company.orgnr,
        "year": year,
        "month_from": eff_from,
        "month_to": eff_to,
        "dry_run": is_dry,
        "save_reconciliation": save_rec,
        "payroll_settings": (
            {
                "underenhet_orgnr": (ps.underenhet_orgnr or "").strip() or None,
                "aga_zone": ps.aga_zone,
            }
            if ps is not None
            else None
        ),
        "employees": [
            {
                "id": e.id,
                "fnr_hmac": e.fnr_hmac,
                "is_active": bool(e.is_active),
                "employments": [
                    {
                        "id": em.id,
                        "arbeidsforhold_id": em.arbeidsforhold_id,
                        "start_date": _str(em.start_date),
                        "end_date": _str(em.end_date),
                    }
                    for em in sorted(e.employments, key=lambda item: item.id)
                ],
            }
            for e in emps
        ],
    }
    if is_file:
        snap["file_sha256"] = file_sha256
        sub_stmt = select(AmeldingSubmission).where(AmeldingSubmission.company_id == company.id)
        if year is not None:
            sub_stmt = sub_stmt.where(
                AmeldingSubmission.year == year,
                AmeldingSubmission.month >= eff_from,
                AmeldingSubmission.month <= eff_to,
            )
        subs_file = list(await db.scalars(sub_stmt.order_by(AmeldingSubmission.id.asc())))
        snap["submissions"] = [
            {"id": s.id, "year": s.year, "month": s.month, "status": s.status} for s in subs_file
        ]
    return [snap]


async def snap_time_entry(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    entry = await timer_service.get_time_entry(db, company=company, entry_id=pk)
    return {
        "kind": "time_entry",
        "id": entry.id,
        "project_id": entry.project_id,
        "worked_on": _str(entry.worked_on),
        "hours": _str(entry.hours),
        "activity": entry.activity,
    }
